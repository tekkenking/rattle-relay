# Build from the repository root using rrelay setup --source.
FROM rust:bookworm@sha256:ee8a3230f0354f37138a93947f3e75893448215e160623e125340aa2da114b1d AS rust
FROM python:3.12-bookworm@sha256:1881c05f01b230414fa4b1fc23f0ac4890a34d1ebdfddbf8e06324dc0bf02ff3
COPY --from=rust /usr/local/cargo/bin/rustup /usr/local/bin/rustup
RUN test "$(uname -m)" = x86_64 && command -v gcc && command -v git && command -v taskset \
    && curl -fsSL --retry 3 https://github.com/bazelbuild/bazelisk/releases/download/v1.31.0/bazelisk-linux-amd64 -o /usr/local/bin/bazel \
    && echo '37c6c243a5a0d2cb6a16a74012c108c47ae9eb5c0455251881e66e7f393a4ce1  /usr/local/bin/bazel' | sha256sum -c - \
    && chmod 755 /usr/local/bin/bazel && ln -s rustup /usr/local/bin/rustc \
    && ln -s rustup /usr/local/bin/cargo && useradd -m -u 10001 relaydev
USER relaydev
WORKDIR /home/relaydev
RUN rustup toolchain install nightly-2026-08-15 --profile minimal --component clippy,rustfmt --target x86_64-unknown-linux-musl \
    && rustup default nightly-2026-08-15 && rustc --version && cargo --version
CMD ["bash"]
