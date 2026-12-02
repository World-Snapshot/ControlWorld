# Community GPU Grant Application

## Project type

Academic research project.

## Requested hardware

1x NVIDIA L40S (48 GB VRAM).

## Application text

World Snapshot Models (WSMs) is an academic computer-vision project that
reformulates visual generation, estimation, conditional control, and
reconstruction through a shared generative backbone. The accompanying paper
trains and evaluates one method on 1,148 visual tasks. This public Space exposes
the complete ControlWorld interface and 133 representative TunnelingNets from
the paper, while also allowing visitors to upload their own inputs and test the
released models beyond the provided examples.

The demo uses a shared FLUX.2 4B backbone and therefore cannot provide usable
interactive inference on CPU hardware. A single L40S provides sufficient VRAM
for the released full-precision runtime while preserving the complete public
interface, including task selection, multimodal inputs, WSG visualization, and
out-of-distribution user inputs. The lightweight task-specific TunnelingNets
share the same backbone, so one GPU serves the entire representative task set.

The project is intended for public research, education, and reproducibility.
The paper, project page, source code, model weights, datasets, documentation,
evaluation scripts, and training records are publicly available. A community
GPU grant would make the results directly testable by researchers and readers
who do not have local GPU access.

Links:

- Space: https://huggingface.co/spaces/FangSen9000/WSM-ControlWorld
- Project page: https://world-snapshot.github.io
- Paper: https://arxiv.org/abs/2611.24917
- Code: https://github.com/World-Snapshot/WSMs
- Model weights: https://huggingface.co/World-Snapshot/WSM_v1
- Datasets: https://huggingface.co/World-Snapshot/datasets

