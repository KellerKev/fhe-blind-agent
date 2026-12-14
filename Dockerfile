# Everything in one image: Pyfhel compiled for Linux, the demo, the agent and the MCP server.
#
#   docker build -t fhe-blind .
#   docker run --rm -it fhe-blind                                   # scripted demo, no AI
#   docker run --rm -it fhe-blind demo --provider ollama --fast     # Ollama on the host
#   docker run --rm -it -e MISTRAL_API_KEY fhe-blind demo --provider mistral --fast
#   docker run --rm -p 8000:8000 fhe-blind ui --host 0.0.0.0         # browser demo: http://localhost:8000
#
# Ollama on the host is reached at host.docker.internal (Docker Desktop, Rancher
# Desktop, OrbStack; on Linux add --add-host=host.docker.internal:host-gateway).
FROM ghcr.io/prefix-dev/pixi:0.70.1

# SEAL's build clones its third-party dependencies with git.
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
# Dependencies first so code changes don't recompile Pyfhel (a few minutes).
COPY pixi.toml pixi.lock ./
# The import check makes a broken Pyfhel build fail here, not at first use.
RUN pixi install --locked && rm -rf /root/.cache \
    && pixi run python -c "from Pyfhel import Pyfhel; Pyfhel()"

COPY blind ./blind
COPY docs/logo.svg ./docs/logo.svg
RUN pixi run make-data

ENV OLLAMA_HOST=http://host.docker.internal:11434 \
    PYTHONUNBUFFERED=1
EXPOSE 8000
ENTRYPOINT ["pixi", "run", "--locked"]
CMD ["demo", "--fast"]
