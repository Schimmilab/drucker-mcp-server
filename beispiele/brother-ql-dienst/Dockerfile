# Brother QL per USB: CUPS (Netzwerkfreigabe) + HTTP-Dienst fuer den drucker-mcp-server in EINEM Container.
# Nur CUPS greift aufs Geraet zu; der Dienst druckt seine brother_ql-Rasterdaten raw ueber dieselbe Queue.
FROM debian:trixie-slim
RUN apt-get update && apt-get install -y --no-install-recommends cups printer-driver-ptouch python3 python3-pil python3-pip \
    && pip3 install --no-cache-dir --break-system-packages brother_ql_next==0.12.0 \
    && rm -rf /var/lib/apt/lists/*
COPY cupsd.conf /etc/cups/cupsd.conf
COPY app.py start.sh /app/
RUN chmod +x /app/start.sh
CMD ["/app/start.sh"]
