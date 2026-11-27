FROM python:3.12-slim
WORKDIR /service
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HF_HOME=/home/appuser/.cache/huggingface HF_HUB_DISABLE_TELEMETRY=1
COPY requirements.txt .
RUN pip install --no-cache-dir torch==2.9.1 --index-url https://download.pytorch.org/whl/cpu && pip install --no-cache-dir -r requirements.txt
# Pin the inspected upstream model implementation; do not execute remote model code.
RUN python -c "import io,urllib.request,zipfile; data=urllib.request.urlopen('https://github.com/shiyu-coder/Kronos/archive/67b630e67f6a18c9e9be918d9b4337c960db1e9a.zip').read(); z=zipfile.ZipFile(io.BytesIO(data)); [z.extract(n,'/opt') for n in z.namelist() if '/model/' in n or n.endswith('/LICENSE')]"
ENV PYTHONPATH=/opt/Kronos-67b630e67f6a18c9e9be918d9b4337c960db1e9a
COPY server.py .
RUN useradd --create-home appuser && mkdir -p /home/appuser/.cache/huggingface && chown -R appuser:appuser /home/appuser/.cache
USER appuser
CMD ["uvicorn","server:app","--host","0.0.0.0","--port","8001"]
