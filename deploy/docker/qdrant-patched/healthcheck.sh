#!/bin/bash
# qdrant's image has bash but no curl or wget, and Docker runs a --health-cmd string under sh,
# which has no /dev/tcp. So the check lives here, is baked into the image, and is run by bash.
# It asks for /healthz and requires a real 200, rather than only proving the port is open.
exec 3<>/dev/tcp/127.0.0.1/6333 || exit 1
printf 'GET /healthz HTTP/1.0\r\n\r\n' >&3 || exit 1
head -1 <&3 | grep -q ' 200' || exit 1
