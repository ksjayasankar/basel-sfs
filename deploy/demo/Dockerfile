# Hosted demo of the SFS Product Knowledge Assistant: helper models, assistant API and browser UI in
# one container. Target: a Hugging Face Docker Space on one 24 GB GPU (A10G small or L4).
#
# Build context: the repository root locally (docker build -f deploy/demo/Dockerfile .) or the
# Space's repository, which deploy_demo.py fills with the same paths. Only code is copied: the index
# is downloaded at start from a private dataset repository (start.sh), and page images are not used.
# Built like src/model_server/Dockerfile: model weights fetched at build time, offline at run time.

FROM pytorch/pytorch:2.14.1-cuda12.6-cudnn9-runtime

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

RUN python3 -m venv --system-site-packages /home/user/venv
COPY --chown=user deploy/demo/requirements.txt /home/user/app/deploy/demo/requirements.txt
RUN pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cu126 -r deploy/demo/requirements.txt \
    && python -c "import torch; assert torch.version.cuda, 'torch has no CUDA support'; print('torch', torch.__version__, 'CUDA', torch.version.cuda)"

# The same helper models as the pipeline's defaults (config/settings.yaml) and the model server image.
ARG EMBED_MODEL=google/embeddinggemma-2
ARG RERANK_MODEL=Qwen/Qwen3-Reranker-0.6B
RUN python -c "import os; from huggingface_hub import snapshot_download; names = [os.environ['EMBED_MODEL'], *os.environ['RERANK_MODEL'].split(',')]; [print('downloaded', snapshot_download(n.strip())) for n in names if n.strip()]"

# HF_HUB_OFFLINE applies to the model server only (start.sh); the index download needs the Hub.
ENV EMBED_MODEL=${EMBED_MODEL} \
    RERANK_MODEL=${RERANK_MODEL} \
    PORT=7860 \
    MODEL_SERVER_PORT=7861

# Code last, so that code changes do not invalidate the model layer. No data/ folder is copied.
COPY --chown=user pyproject.toml /home/user/app/pyproject.toml
COPY --chown=user config /home/user/app/config
COPY --chown=user src/model_server /home/user/app/src/model_server
COPY --chown=user src/sfs_assistant /home/user/app/src/sfs_assistant
COPY --chown=user src/ui-react/dist /home/user/app/src/ui-react/dist
COPY --chown=user deploy/demo/start.sh /home/user/app/deploy/demo/start.sh
RUN mkdir -p /home/user/app/data

EXPOSE 7860
# Secrets: SFS_ACCESS_PASSWORD, LLM_API_KEY, HF_TOKEN (reads the index). Variables: LLM_NAME,
# LLM_BASE_URL, INDEX_REPO. start.sh refuses to start without SFS_ACCESS_PASSWORD.
CMD ["bash", "/home/user/app/deploy/demo/start.sh"]
