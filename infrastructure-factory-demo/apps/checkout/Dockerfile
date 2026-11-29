# Built by bootstrap/build-images.sh with the pinned base images from versions.env.
#   FAULT=""     -> factory.local/checkout:good
#   FAULT="pool" -> factory.local/checkout:faulty
ARG GO_BUILD_IMAGE
ARG RUNTIME_BASE_IMAGE

FROM ${GO_BUILD_IMAGE} AS build
WORKDIR /src
COPY go.mod go.sum ./
RUN --mount=type=cache,target=/go/pkg/mod go mod download
COPY *.go ./
RUN --mount=type=cache,target=/go/pkg/mod --mount=type=cache,target=/root/.cache/go-build \
    CGO_ENABLED=0 go test ./... && \
    CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /out/checkout .

FROM ${RUNTIME_BASE_IMAGE}
ARG FAULT=""
ARG VERSION=dev
ENV FAULT=${FAULT} SERVICE_VERSION=${VERSION}
COPY --from=build /out/checkout /checkout
USER nonroot
EXPOSE 8080
ENTRYPOINT ["/checkout"]
