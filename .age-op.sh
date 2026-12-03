#!/bin/bash
# age wrapper for chezmoi: reads the private key from 1Password when decrypting

# brew may not be in $PATH yet during the first apply
PATH="${PATH}:/opt/homebrew/bin"

for arg in "$@"; do
    case "${arg}" in
    -d | --decrypt)
        key="$(op read 'op://uv4zpb3k3i27ffrbl5jnthkcdm/e74rupneclawkvqhua4k7j7rmi/identity' </dev/null)" || exit 1
        exec age --identity <(printf '%s\n' "${key}") "$@"
        ;;
    esac
done

exec age "$@"
