FROM debian:trixie-slim
RUN sed -i 's|deb.debian.org|mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list.d/debian.sources && \
    apt-get update && \
    apt-get install -y --no-install-recommends nfs-ganesha nfs-ganesha-vfs rpcbind netbase && \
    rm -rf /var/lib/apt/lists/*
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
EXPOSE 111/tcp 111/udp 2049/tcp 2049/udp 20048/tcp 20048/udp
ENTRYPOINT ["/entrypoint.sh"]
