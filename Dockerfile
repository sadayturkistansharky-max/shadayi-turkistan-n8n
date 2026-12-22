FROM ghcr.io/n8n-io/n8n:1.120.4

USER root

RUN apk add --no-cache \
    python3 \
    py3-pip \
    py3-pillow \
    py3-numpy \
    py3-cairo \
    py3-gobject3 \
    pango \
    ffmpeg \
    curl \
    font-noto-arabic \
    font-noto && \
    pip3 install --no-cache-dir --break-system-packages --upgrade "yt-dlp[default]" edge-tts

COPY --chown=node:node assets /home/node/assets
COPY --chown=node:node media_processor.py /home/node/media_processor.py
COPY --chown=node:node boot.js /home/node/boot.js
COPY --chown=node:node workflows /home/node/workflows-templates
RUN chmod +x /home/node/media_processor.py

USER node

EXPOSE 7860

ENTRYPOINT ["node", "/home/node/boot.js"]
