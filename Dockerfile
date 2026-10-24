# The RIPB Hub server (pages + API + slip reader) as one container, written for a free Hugging Face Space (Docker).
# The disk is wiped on every restart, so backend/persist.py mirrors the data to a private Supabase Storage bucket.
# Build without TrOCR (smaller, quicker, weaker on names):  --build-arg WITH_TROCR=0
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr && rm -rf /var/lib/apt/lists/*
RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user PATH=/home/user/.local/bin:$PATH PYTHONUNBUFFERED=1 \
    PB_DATA_DIR=/home/user/data PB_HTTPS=1 FORWARDED_ALLOW_IPS=* HF_HOME=/home/user/hf
WORKDIR /home/user/app
COPY --chown=user requirements.txt requirements-trocr.txt ./
RUN pip install --no-cache-dir -r requirements.txt
ARG WITH_TROCR=1
RUN if [ "$WITH_TROCR" = "1" ]; then \
      pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu && \
      pip install --no-cache-dir -r requirements-trocr.txt && \
      python -c "from transformers import TrOCRProcessor, VisionEncoderDecoderModel, AutoTokenizer, AutoModelForCausalLM as L; m='microsoft/trocr-base-handwritten'; TrOCRProcessor.from_pretrained(m); VisionEncoderDecoderModel.from_pretrained(m); AutoTokenizer.from_pretrained('distilgpt2'); L.from_pretrained('distilgpt2')"; \
    fi
COPY --chown=user backend backend
COPY --chown=user frontend frontend
EXPOSE 7860
CMD ["python", "-m", "backend.serve", "--host", "0.0.0.0", "--port", "7860"]
