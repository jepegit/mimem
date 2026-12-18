#!/bin/sh
# Run a build step, trusting an extra CA certificate if one was passed as the `ca` build secret.
#
# Some company and research networks inspect TLS with their own certificate authority, and
# every download in the image build then fails certificate checks. `docker build --secret
# id=ca,src=proxy-ca.crt` fixes that for the build only: the certificate is combined with the
# public ones in a temporary file and never written into the image.
set -eu
if [ -s /run/secrets/ca ]; then
    bundle=/tmp/build-ca-bundle.pem
    trap 'rm -f "$bundle"' EXIT
    cat /etc/ssl/certs/ca-certificates.crt /run/secrets/ca > "$bundle"
    export SSL_CERT_FILE="$bundle" PIP_CERT="$bundle" NODE_EXTRA_CA_CERTS="$bundle"
fi
"$@"
