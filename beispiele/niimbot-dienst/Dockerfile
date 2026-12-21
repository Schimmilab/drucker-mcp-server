# Niimbot per USB-Seriell als HTTP-Dienst. Build-Kontext: Repo-Wurzel (braucht src/drucker_mcp/niimbot.py).
FROM python:3.12-slim
RUN pip install --no-cache-dir pillow==13.0.0 pyserial==3.5
COPY src/drucker_mcp/niimbot.py beispiele/niimbot-dienst/app.py /app/
WORKDIR /app
CMD ["python", "-u", "app.py"]
