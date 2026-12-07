FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /backend

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock ./

RUN uv sync --locked --no-dev

COPY . .

ENV PATH="/backend/.venv/bin:$PATH"

RUN mkdir -p /backend/temp_uploads

ENV FORWARDED_ALLOW_IPS=127.0.0.1

EXPOSE 8000

# Keep Uvicorn's proxy trust limited to loopback by default. Set
# FORWARDED_ALLOW_IPS to the exact address/CIDR of your reverse proxy when
# deploying behind one; never use "*".
CMD ["sh", "-c", "uvicorn server:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips=${FORWARDED_ALLOW_IPS:-127.0.0.1}"]