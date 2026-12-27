#!/usr/bin/env bash
# Build the one-file distribution from reviewed local sources. The release
# workflow passes its directory of digest-pinned Compose and runner files.
bundle() {
    local line file src entry
    local module='^source "\$SCRIPT_DIR/installer/([a-z]+\.sh)"$'
    while IFS= read -r line; do
        if [[ $line =~ $module ]]; then
            entry=${BASH_REMATCH[1]}
            if [[ $entry == bundle.sh ]]; then
                printf '%s\n' 'bundle() { cat -- "$SCRIPT_PATH"; }'
            else
                tail -n +2 "$SCRIPT_DIR/installer/$entry"
            fi
        elif [[ $line == '        # BUNDLED_ASSETS' ]]; then
            for file in "${ASSETS[@]}" steam/streamarr-steam; do
                src="$SCRIPT_DIR/docker/$file"
                if [[ -n ${1:-} ]]; then
                    case $file in
                        docker-compose.yml) src="$1/compose.yaml" ;;
                        runner.yaml) src="$1/runner.yaml" ;;
                    esac
                fi
                if [[ ! -s $src ]] || grep -Fxq 'STREAMARR_EOF' "$src"; then fatal "Cannot embed $file"; fi
                printf "        %s) cat <<'STREAMARR_EOF'\n" "$file"
                cat "$src"
                printf 'STREAMARR_EOF\n        ;;\n'
            done
        else
            printf '%s\n' "$line"
        fi
    done < "$SCRIPT_DIR/streamarr.sh"
}
