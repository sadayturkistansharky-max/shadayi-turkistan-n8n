FROM ghcr.io/n8n-io/n8n:1.120.4

COPY --chown=node:node boot.js /home/node/boot.js
COPY --chown=node:node workflows /home/node/workflows-templates

EXPOSE 7860

ENTRYPOINT ["node", "/home/node/boot.js"]
