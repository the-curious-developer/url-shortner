#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077

if [ ! -f .env ]; then
    cp .env.example .env
fi

if ! grep -q '^JWT_SECRET=.' .env; then
    secret=$(openssl rand -hex 32)
    if grep -q '^JWT_SECRET=$' .env; then
        temp=$(mktemp .env.XXXXXXXX)
        sed "s/^JWT_SECRET=$/JWT_SECRET=$secret/" .env > "$temp"
        mv "$temp" .env
    else
        printf '\nJWT_SECRET=%s\n' "$secret" >> .env
    fi
fi

exec docker compose up --build -d --wait
