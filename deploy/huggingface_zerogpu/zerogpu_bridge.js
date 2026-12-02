/* Bridge the unmodified ControlWorld WSM browser plugin to Gradio named APIs. */

const jobs = new Map();

function apiUrl(apiName, eventId = "") {
    const base = new URL("./", window.location.href);
    const suffix = eventId ? `/${encodeURIComponent(eventId)}` : "";
    return new URL(`gradio_api/call/${apiName}${suffix}`, base).href;
}

async function beginCall(apiName, payload) {
    const response = await fetch(apiUrl(apiName), {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({data: [payload]}),
    });
    if (!response.ok) {
        throw new Error(`Gradio ${apiName} request failed: HTTP ${response.status}`);
    }
    const document = await response.json();
    if (!document.event_id) throw new Error(`Gradio ${apiName} returned no event ID`);
    return document.event_id;
}

async function readEvents(apiName, eventId, onValue) {
    const response = await fetch(apiUrl(apiName, eventId), {cache: "no-store"});
    if (!response.ok || !response.body) {
        throw new Error(`Gradio ${apiName} event stream failed: HTTP ${response.status}`);
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let pending = "";
    let lastValue = null;
    while (true) {
        const {value, done} = await reader.read();
        pending += decoder.decode(value || new Uint8Array(), {stream: !done});
        const blocks = pending.split(/\n\n/);
        pending = blocks.pop() || "";
        for (const block of blocks) {
            let event = "message";
            const dataLines = [];
            for (const line of block.split(/\r?\n/)) {
                if (line.startsWith("event:")) event = line.slice(6).trim();
                if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
            }
            if (!dataLines.length) continue;
            const raw = dataLines.join("\n");
            if (event === "error") throw new Error(raw || `${apiName} failed`);
            let parsed;
            try { parsed = JSON.parse(raw); } catch { continue; }
            const current = Array.isArray(parsed) ? parsed[0] : parsed;
            if (current !== undefined && current !== null) {
                lastValue = current;
                onValue?.(current, event);
            }
        }
        if (done) break;
    }
    return lastValue;
}

async function callCpu(payload) {
    const eventId = await beginCall("wsm_cpu", payload);
    return readEvents("wsm_cpu", eventId);
}

async function startGpu(request) {
    const eventId = await beginCall("wsm_inference", request);
    const state = {
        status: "starting",
        job_id: eventId,
        log: "[Browser] Request entered the Hugging Face ZeroGPU queue...",
    };
    jobs.set(eventId, state);
    readEvents("wsm_inference", eventId, snapshot => {
        jobs.set(eventId, {...snapshot, job_id: eventId});
    }).catch(error => {
        jobs.set(eventId, {
            status: "failed",
            job_id: eventId,
            error_message: error.message || String(error),
            log: `${state.log}\n[ZeroGPU] ERROR: ${error.message || error}`,
        });
    });
    return state;
}

function installTransport() {
    window.controlWaveWebSocket = {
        isConnected: true,
        async sendRequest(_pluginId, payload) {
            const action = payload?.action;
            if (action === "start_inference") return startGpu(payload.data || {});
            if (action === "get_inference_status") {
                const id = String(payload?.data?.job_id || "");
                return jobs.get(id) || {
                    status: "starting", job_id: id,
                    log: "[Browser] Waiting for the ZeroGPU worker...",
                };
            }
            return callCpu(payload || {});
        },
    };
    window.dispatchEvent(new Event("websocket-connected"));
}

async function waitForHost() {
    for (let attempt = 0; attempt < 200; attempt += 1) {
        const host = document.querySelector("#wsm-standalone-root");
        if (host) return host;
        await new Promise(resolve => window.setTimeout(resolve, 50));
    }
    throw new Error("The WSM application host was not mounted by Gradio");
}

export async function mount() {
    if (window.__wsmZeroGpuMounted) return;
    window.__wsmZeroGpuMounted = true;
    installTransport();
    const host = await waitForHost();
    const moduleUrl = window.__WSM_PLUGIN_MODULE_URL__;
    if (!moduleUrl) throw new Error("WSM plugin module URL is unavailable");
    const {default: WSMInferencePlugin} = await import(moduleUrl);
    const plugin = new WSMInferencePlugin();
    window.__wsmZeroGpuPlugin = plugin;
    await plugin.render(host);
}
