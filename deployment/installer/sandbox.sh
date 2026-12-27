#!/usr/bin/env bash
# The API can opt in to this named policy only after the Docker operator
# installs the bundled rules. Never accept a profile path from the browser.
valve_host_type() {
    if [[ -r /sys/module/apparmor/parameters/enabled ]] &&
        grep -qi '^y' /sys/module/apparmor/parameters/enabled; then
        printf 'apparmor'
    elif [[ -e /sys/fs/selinux/enforce ]]; then
        printf 'selinux'
    else
        printf 'other'
    fi
}

configure_valve_profile() {
    VALVE_SANDBOX=false
    $GAMING || return 0
    case "$(valve_host_type)" in
        apparmor)
            if ! command -v apparmor_parser >/dev/null || [[ ! -d /etc/apparmor.d ]]; then
                info "The optional Steam profile needs apparmor_parser and /etc/apparmor.d on the Docker host."
                return
            fi
            info "Some Steam and GE-Proton games need Valve's nested sandbox."
            info "The optional streamarr-steam profile allows extra mounts inside that sandbox."
            info "A Streamarr admin must enable it separately for Steam or GE-Proton on this host."
            if yes_no "Install this AppArmor profile and allow the runtime to offer it?"; then VALVE_SANDBOX=true; fi
            ;;
        selinux)
            info "SELinux is active. Keep its default container policy. No AppArmor profile is needed."
            ;;
    esac
}

install_valve_profile() (
    ((EUID == 0)) || fatal "Run as root on the Docker host."
    [[ $(valve_host_type) == apparmor ]] || fatal "AppArmor must be active on this Docker host."
    command -v apparmor_parser >/dev/null || fatal "Install apparmor_parser on the Docker host."
    local dest=/etc/apparmor.d/streamarr-steam tmp
    [[ -d /etc/apparmor.d && ! -L $dest ]] || fatal "Check the AppArmor installation directory."
    umask 077
    tmp=$(mktemp /etc/apparmor.d/.streamarr.XXXXXXXX)
    trap 'rm -f -- "$tmp"' EXIT
    asset steam/streamarr-steam > "$tmp"
    apparmor_parser -Q -T "$tmp" || fatal "AppArmor rejected the bundled policy. No profile was changed."
    if [[ -e $dest ]]; then
        [[ -f $dest ]] && cmp -s -- "$tmp" "$dest" ||
            fatal "An existing AppArmor profile differs. Review /etc/apparmor.d/streamarr-steam manually."
    else
        chmod 0644 "$tmp"
        ln -T -- "$tmp" "$dest" || fatal "Could not install the new profile."
    fi
    apparmor_parser -r -T "$dest" || fatal "Could not activate the Steam profile. Check the kernel and parser."
    info "Profile loaded. Standard Docker confinement remains the default."
)
