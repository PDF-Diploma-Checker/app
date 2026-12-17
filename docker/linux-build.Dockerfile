# Build environment of the Linux release variants. Same image for CI and for a local build:
#   tools/docker_build_linux.sh base|cpu|gpu
# ubuntu 22.04 on purpose: its glibc is old, so the build runs on older distributions too. The gpu variant needs the
# CUDA toolkit to compile llama.cpp, so it starts from NVIDIA's devel image of the same Ubuntu (no GPU is needed to build).
ARG BASE_IMAGE=ubuntu:22.04
FROM ${BASE_IMAGE}

ENV DEBIAN_FRONTEND=noninteractive
# build tools for llama.cpp and the libraries Qt needs at run time (the build ends with a smoke test of the application)
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl git python3 build-essential cmake ninja-build pkg-config \
        libgl1 libegl1 libglib2.0-0 libdbus-1-3 libfontconfig1 libxkbcommon0 libxkbcommon-x11-0 libx11-6 libxcb-cursor0 \
    && rm -rf /var/lib/apt/lists/*

# The gpu variant also builds llama.cpp with Vulkan (AMD, Intel and other cards, see tools/add_vulkan_llama.py), which
# needs the Vulkan SDK: glslc compiles the shaders, the headers and the loader are for building only (the app uses the
# loader that comes with the graphics driver of the user's computer). LunarG's tarball: Ubuntu 22.04 has no glslc.
ARG VULKAN_SDK_VERSION=1.4.309.0
RUN if [ -d /usr/local/cuda ]; then \
        apt-get update && apt-get install -y --no-install-recommends xz-utils && rm -rf /var/lib/apt/lists/* \
        && mkdir -p /opt/vulkan \
        && curl -LsSf "https://sdk.lunarg.com/sdk/download/${VULKAN_SDK_VERSION}/linux/vulkansdk-linux-x86_64-${VULKAN_SDK_VERSION}.tar.xz" \
           | tar -xJ -C /opt/vulkan \
        && ln -s "/opt/vulkan/${VULKAN_SDK_VERSION}/x86_64" /opt/vulkan/sdk \
        && /opt/vulkan/sdk/bin/glslc --version; \
    fi
ENV VULKAN_SDK=/opt/vulkan/sdk \
    PATH=/opt/vulkan/sdk/bin:${PATH}

RUN curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh

# A build machine has no NVIDIA driver, so libcuda.so.1 does not exist, but llama.cpp's tools and libggml-cuda.so are
# linked against it. CUDA's stub library stands in for it while building and in the smoke test; it is not packed into
# the application (PyInstaller never bundles libcuda), the driver of the user's computer is used there.
RUN if [ -d /usr/local/cuda/lib64/stubs ]; then ln -sf libcuda.so /usr/local/cuda/lib64/stubs/libcuda.so.1; fi
ENV LIBRARY_PATH=/usr/local/cuda/lib64/stubs \
    LDFLAGS=-Wl,-rpath-link=/usr/local/cuda/lib64/stubs

WORKDIR /src
ENTRYPOINT ["/src/docker/build_in_container.sh"]
