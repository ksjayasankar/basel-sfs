# Model server for the SFS Product Knowledge Assistant.
# Target: Hugging Face Docker Space on one 24 GB GPU (A10G small or L4).
# Build context: this folder only (it is pushed to the Space as its own repository).

# CUDA 12.6 build of PyTorch 2.14.1 on Ubuntu 24.04 with Python 3.12. CUDA 12 builds run on any
# driver from the 525 series up (minor version compatibility); a CUDA 13 build would need 580+.
FROM pytorch/pytorch:2.14.1-cuda12.6-cudnn9-runtime

# Ubuntu 24.04 marks the system Python as externally managed, so our packages go into a virtual
# environment. python3-venv provides ensurepip for it.
# Ubuntu 24.04 images ship a user "ubuntu" with UID 1000; Spaces run as UID 1000, so replace it
# with the "user" account the Spaces documentation uses.
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3-venv \
    && rm -rf /var/lib/apt/lists/* \
    && (userdel -r ubuntu 2>/dev/null || true) \
    && useradd -m -u 1000 user

USER user
ENV HOME=/home/user \
    PATH=/home/user/venv/bin:$PATH \
    HF_HOME=/home/user/.cache/huggingface \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
WORKDIR /home/user/app

# --system-site-packages keeps the base image's CUDA build of torch visible inside the venv.
# requirements.txt pins torch to the base image's version, so pip leaves it in place; the extra
# index only matters if torchvision is missing from the base image (it then gets the cu126 build).
RUN python3 -m venv --system-site-packages /home/user/venv
COPY --chown=user requirements.txt /home/user/app/requirements.txt
RUN pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cu126 -r requirements.txt \
    && python -c "import torch, torchvision; assert torch.version.cuda, 'torch has no CUDA support'; print('torch', torch.__version__, 'CUDA', torch.version.cuda, 'torchvision', torchvision.__version__)"

# Download the weights at build time so that waking the Space from sleep only reads local disk.
# On Hugging Face, Space variables with these names are passed in as build arguments.
ARG EMBED_MODEL=google/embeddinggemma-2
# The small re-ranker is the pipeline's default since 5 December 2026. To serve the 4B as well, set the Space
# variable RERANK_MODEL=Qwen/Qwen3-Reranker-0.6B,Qwen/Qwen3-Reranker-4B before the build (about 8 GB more).
ARG RERANK_MODEL=Qwen/Qwen3-Reranker-0.6B
RUN python -c "import os; from huggingface_hub import snapshot_download; names = [os.environ['EMBED_MODEL'], *os.environ['RERANK_MODEL'].split(',')]; [print('downloaded', snapshot_download(n.strip())) for n in names if n.strip()]"

# Offline at runtime: no Hub calls on start, and a model that is not in the image fails loudly.
ENV EMBED_MODEL=${EMBED_MODEL} \
    RERANK_MODEL=${RERANK_MODEL} \
    HF_HUB_OFFLINE=1 \
    HOST=0.0.0.0 \
    PORT=7860

# Code last, so that code changes do not invalidate the model layer.
COPY --chown=user . /home/user/app/model_server

EXPOSE 7860
# MODEL_SERVER_TOKEN must be set as a Space secret; the server refuses to start without it.
CMD ["python", "-m", "model_server.app"]
