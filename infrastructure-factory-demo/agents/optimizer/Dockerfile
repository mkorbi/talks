# Built by bootstrap/build-images.sh with the pinned images from versions.env.
# Build context: agents/ (this agent and the shared agent kit), plus the named
# contexts skills (skills/), gitops (gitops/platform-gitops/) and goose (the
# pinned, checksum-verified static goose binaries from .cache/goose/bin/).
ARG PYTHON_IMAGE
ARG UV_IMAGE

FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY kit /app/kit
WORKDIR /app/optimizer
COPY optimizer/pyproject.toml optimizer/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project --no-editable --reinstall-package agent-kit
COPY optimizer/src ./src
COPY optimizer/tests ./tests
COPY optimizer/recipe.yaml ./recipe.yaml
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-editable --reinstall-package agent-kit && \
    .venv/bin/python -m unittest discover -s tests

FROM ${PYTHON_IMAGE}
ARG TARGETARCH
COPY --from=build /app/optimizer/.venv /app/optimizer/.venv
COPY --from=goose goose-${TARGETARCH} /usr/local/bin/goose
# goose's workspace: the GitOps repo's AGENTS.md and the platform's skill.
COPY --from=gitops AGENTS.md /app/workspace/AGENTS.md
COPY --from=skills improve-the-line /app/workspace/.agents/skills/improve-the-line
COPY optimizer/recipe.yaml /app/recipe.yaml
ENV PATH=/app/optimizer/.venv/bin:/usr/local/bin:$PATH PYTHONUNBUFFERED=1
USER 65532
CMD ["optimizer"]
