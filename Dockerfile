FROM docker.n8n.io/n8nio/n8n:latest

USER root

# Install curl and ca-certificates for healthchecks and webhook registration
RUN apk add --no-cache curl ca-certificates tzdata

# Copy startup script and workflow templates
COPY entrypoint.sh /entrypoint.sh
COPY workflows /home/node/workflows-templates
RUN sed -i 's/\r$//' /entrypoint.sh && \
    chmod +x /entrypoint.sh && \
    mkdir -p /home/node/.n8n && \
    chown -R node:node /home/node/.n8n /home/node/workflows-templates /entrypoint.sh

USER node

EXPOSE 7860

ENTRYPOINT ["/entrypoint.sh"]
