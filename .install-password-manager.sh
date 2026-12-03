#!/bin/sh

# exit immediately if both op and age are already in $PATH
type op >/dev/null 2>&1 && type age >/dev/null 2>&1 && exit

case "$(uname -s)" in
Darwin)
    if ! type brew >/dev/null 2>&1; then
        echo 'Installing brew'
        INTERACTIVE=1 /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/master/install.sh || true)"
        eval "$(/opt/homebrew/bin/brew shellenv || true)"
        # shellcheck disable=SC2016
        echo 'eval "$(/opt/homebrew/bin/brew shellenv)"' >> ~/.zprofile
    fi

    # age is needed before chezmoi reads the source state, so brew bundle and mise are too late
    type age >/dev/null 2>&1 || brew install age

    if ! type op >/dev/null 2>&1; then
        brew install --casks "1password-cli" "1password@beta"
        echo 'Login to 1password and enable the CLI'
    fi
    ;;
Linux)
    # commands to install password-manager-binary on Linux
    # TODO: Implement based on arch/debian/containers
    ;;
*)
    echo "unsupported OS"
    exit 1
    ;;
esac
