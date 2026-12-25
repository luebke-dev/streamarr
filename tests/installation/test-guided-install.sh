#!/usr/bin/env bash
# Exercise the exact bundled payload, Compose merges and simulated host inventory.
set -euo pipefail
installer=${1:?bundled installer}
here=$(cd "$(dirname "$0")" && pwd)
base=${2:?test scratch directory}/guided
mkdir -p "$base"/{media/movies,fixtures}
# shellcheck source=../../deployment/streamarr.sh
source "$installer"
unset COMPOSE_FILE COMPOSE_ENV_FILES COMPOSE_PROFILES IMAGE_TAG COMPOSE_PROJECT_NAME
printf 'keep' > "$base/media/movies/file"
INSTALL_DIR="$base/install"
STATE_ROOT="$base/state"
printf '%s\n' '' '' y "$base/Postgres" "$base/redis" "$base/art cache" "$base/tmp" \
    "$base/nzb" "$base/bt" "$base/coordinator" "$base/backups" n "$base/media" y \
    '' '' "$base/My music" '' '' n >"$base/answers"
configure_storage <"$base/answers" >"$base/plan" 2>&1
validate_configuration
# Literal interpolation must be rejected, never evaluated.
# shellcheck disable=SC2016
for invalid in / /etc /var/lib/docker/images '../tmp' '/tmp/${HOME}' '/tmp/Games:rw' "/tmp/a'b" '/tmp/path/../media'; do
    if valid_path "$invalid"; then echo "Unsafe mount was accepted" >&2; exit 1; fi
done
if (paths[cache]="$base/state/secrets"; validate_configuration) >/dev/null 2>&1; then exit 1; fi
if (paths[music]="$base/media/movies/albums"; validate_configuration) >/dev/null 2>&1; then exit 1; fi
if (STATE_ROOT="$base/media"; validate_configuration) >/dev/null 2>&1; then exit 1; fi
if (INSTALL_DIR="$base/media"; validate_configuration) >/dev/null 2>&1; then exit 1; fi
if (INSTALL_DIR="$base/state/subdir"; validate_configuration) >/dev/null 2>&1; then exit 1; fi
for invalid in example.org:80 localhost 'https://media.example.org' 'a..b' 'bad name.example' '127.0.0.1' '-host.example' 'a.example{bad}'; do
    if valid_domain "$invalid"; then echo "Invalid hostname was accepted" >&2; exit 1; fi
done
valid_domain "media-1.example.org"

# A virtual display, an AMD iGPU, two NVIDIA cards and an Intel iGPU.
sys="$base/fixtures"
fake_gpu() {
    local pci="$sys/sys/bus/pci/devices/0000:$1:00.0"
    mkdir -p "$pci/drm" "$sys/dev/dri"
    printf '0x030000\n' >"$pci/class"
    printf '%s\n' "$2" >"$pci/vendor"
    if [[ -n ${3:-} ]]; then
        local dev
        for dev in "card$3" "renderD$((128+$3))"; do
            mkdir "$pci/drm/$dev"
            ln -s /dev/null "$sys/dev/dri/$dev"
        done
    fi
}
fake_gpu 01 0x1234 0
fake_gpu 02 0x1002 1
fake_gpu 03 0x10de 2
fake_gpu 04 0x10de 3
fake_gpu 05 0x8086 4
fake_gpu 06 0x8086
# NVIDIA device minors need not match either the DRM node or the PCI order.
fake_nvidia() {
    local path="$sys/proc/driver/nvidia/gpus/0000:$1:00.0"
    mkdir -p "$path"
    printf 'GPU UUID: %s\nDevice Minor: \t %s\n' "$2" "$3" >"$path/information"
    ln -s /dev/null "$sys/dev/nvidia$3"
}
fake_nvidia 03 GPU-abc1 5
fake_nvidia 04 GPU-def2 7
ln -s /dev/null "$sys/dev/nvidiactl"
lspci() { :; }
nvidia-smi() { printf '%s\n' '00000000:03:00.0, GPU-abc1, Test card one' '00000000:04:00.0, GPU-def2, Test card two'; }
docker() { [[ $1 == info ]] && echo '{"nvidia":{}}'; }
GAMING=false
connection_info >"$base/media-ports"
if grep -q 'WebRTC\|19302' "$base/media-ports"; then exit 1; fi
GAMING=true
connection_info >"$base/game-ports"
grep -Fq 'dynamic WebRTC UDP' "$base/game-ports"
grep -Fq 'outbound UDP 19302' "$base/game-ports"
grep -Fq '#udp-ports-for-gaming' "$base/game-ports"
if grep -q '48100' "$base/game-ports"; then exit 1; fi
select_gpus "$sys" <<< $'y\nn\ny\ny' >"$base/gpus" 2>&1
[[ ${#gpu_names[@]} == 3 && ${#nvidia[@]} == 1 && ${nvidia[0]} == GPU-def2 ]]
[[ ${gpu_devices[*]} == "/dev/dri/renderD129 GPU-def2 /dev/dri/renderD132" ]]
grep -q 'Unavailable' "$base/gpus"
(
    select_gpus "$sys" <<< $'n\ny\ny\nn' >"$base/two-nvidia" 2>&1
    [[ $(printf '%s\n' "${nodes[@]}" | grep -cx /dev/nvidiactl) == 1 ]]
    [[ " ${nodes[*]} " == *' /dev/nvidia5 '* && " ${nodes[*]} " == *' /dev/nvidia7 '* ]]
    select_gpus "$sys" <<< $'y\nn\nn\nn' >"$base/just-amd" 2>&1
    [[ ${nodes[*]} != *nvidia* ]]
    # A missing or mismatched driver record must never grant the wrong card.
    add_nvidia_devices "$sys" 0000:03:00.0 GPU-def2 >"$base/wrong-card"
    add_nvidia_devices "$sys" 0000:09:00.0 GPU-def2 >"$base/missing-card"
    [[ ${nodes[*]} != *nvidia* ]]
    GAMING=false
    select_gpus "$sys" <<< $'n\nn\ny\nn' >"$base/transcode-only" 2>&1
    [[ ${nodes[*]} == /dev/dri/renderD131 && ${nvidia[*]} == GPU-def2 ]]
    if grep -Fq 'runtime: nvidia' <<<"$(write_gpu_grants)"; then exit 1; fi
)
(
    nvidia-smi() { return 1; }
    select_gpus "$sys" <<< $'n\nn' >"$base/no-driver" 2>&1
    grep -q 'host driver must list' "$base/no-driver"
    [[ ${#gpu_devices[@]} == 0 ]]
    docker() { exit 97; }
    preflight_gpus
)
(
    mkdir -p "$sys/sys/module/nvidia_drm/parameters"
    echo N >"$sys/sys/module/nvidia_drm/parameters/modeset"
    docker() { echo '{}'; }
    ldconfig() { echo 'libGLX_nvidia.so.0 (libc6,x86-64) => /lib64/libGLX_nvidia.so.0'; }
    select_gpus "$sys" <<< $'n\ny\nn\nn' >"$base/no-toolkit" 2>&1
    grep -q 'NVIDIA Container Toolkit' "$base/no-toolkit"
    grep -q 'nvidia_drm.modeset=1' "$base/no-toolkit"
    grep -q 'No 32-bit NVIDIA' "$base/no-toolkit"
    ldconfig() { echo 'libGLX_nvidia.so.0 (libc6) => /lib/i386-linux-gnu/libGLX_nvidia.so.0'; }
    check_nvidia_gaming renderD130 /no-modeset >"$base/compat32"
    [[ ! -s $base/compat32 ]]
)
unset -f docker lspci nvidia-smi

# Resolve the Coordinator image with real Compose. Only simulate the GPU hardware
# and container process. CI must never expose an actual device to a test.
(
    stat() {
        if [[ ${!#} == /dev/dri/* ]]; then echo 104; else command stat "$@"; fi
    }
    docker() {
        case "$1 $2" in
            'compose -p') command docker "$@" ;;
            'compose images') echo installed-image ;;
            'image inspect') return 1 ;;
            'pull '*) printf '%s\n' "$2" >"$base/pull" ;;
            'run --rm')
                printf '%s\n' "$*" >>"$base/runs"
                cat >"$base/probe.py"
                [[ ${fail_probe:-} != 1 ]] ;;
            *) echo "Unexpected docker command" >&2; exit 97 ;;
        esac
    }
    preflight_gpus >"$base/results"
    grep -Eq '/streamarr-coordinator:.*@sha256:' "$base/pull"
    [[ $(wc -l <"$base/runs") == 3 ]]
    for arg in --network=none --pull=never --read-only --user=1001:1001 --cap-drop=ALL \
        --security-opt=no-new-privileges LD_LIBRARY_PATH=/usr/local/lib "$(cat "$base/pull")"; do
        [[ $(grep -Fc -- "$arg" "$base/runs") == 3 ]]
    done
    if grep -Eq 'GPU-abc1|docker.sock|--privileged|--mount|--volume| -v |/library|/dev/dri/card' "$base/runs"; then exit 1; fi
    [[ $(grep -c -- '--gpus device=GPU-def2' "$base/runs") == 1 ]]
    [[ $(grep -Fc -- '--runtime=nvidia --env VK_LOADER_DRIVERS_SELECT=*nvidia*' "$base/runs") == 1 ]]
    [[ $(grep -c -- '--device /dev/dri/renderD[0-9]*:/dev/dri/renderD[0-9]*:rw --group-add 104' "$base/runs") == 2 ]]
    python3 "$here/test-gpu-probe.py" "$base/probe.py"
    # A failed check must stop before project creation. Selecting CPU only
    # after a failed card must drop old devices, groups and NVIDIA variables.
    fail_probe=1
    if (preflight_gpus <<< n) >"$base/aborted" 2>&1; then exit 1; fi
    grep -q 'GPU check failed' "$base/aborted"
    [[ ! -e $base/install && ! -e $base/state ]]
    select_gpus() {
        nodes=(); groups=(); nvidia=(); gpu_names=(); gpu_devices=()
        if [[ ${2:-} == 'Test this GPU?' ]]; then gpu_names=(Test); gpu_devices=(GPU-abc1); fi
    }
    storage_overrides
    preflight_gpus <<< $'y\nn\ny' >"$base/fallback" 2>&1
    if grep -Eq 'NVIDIA|devices:|group_add:' <<<"$(write_override)"; then exit 1; fi
    grep -q 'CPU only' "$base/fallback"
    # The manager reuses the installed image and never downloads a diagnostic image.
    fail_probe=0
    check_installed_gpus <<< n >"$base/diagnostic" 2>&1
    grep -Fq 'installed-image' <<<"$(tail -1 "$base/runs")"
    if grep -Fq -- '--runtime=nvidia' <<<"$(tail -1 "$base/runs")"; then exit 1; fi
)

generate() (
    INSTALL_DIR="$base/$1"
    mkdir "$INSTALL_DIR"
    configure_network >"$INSTALL_DIR/dialog" 2>&1
    storage_overrides
    write_docker_compose
    write_env_file
    cd "$INSTALL_DIR"
    docker compose config --format json >"$base/$1.json"
    [[ $(stat -c %a .env) == 600 ]]
    if write_docker_compose 2>/dev/null; then exit 1; fi
)
generate local <<< $'1\n3010'
generate external <<< $'2\n3011\nmedia.example.org'
generate auto <<< $'3\n3012\nmedia.example.org'
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=media.example.org \
    -addext subjectAltName=DNS:media.example.org -keyout "$base/key.pem" -out "$base/cert.pem" 2>/dev/null
generate own < <(printf '%s\n' 4 3013 media.example.org "$base/cert.pem" "$base/key.pem")
if (DOMAIN=another.example.org; CERT_FILE="$base/cert.pem"; KEY_FILE="$base/key.pem"; check_certificate) >/dev/null 2>&1; then exit 1; fi
if (DOMAIN=media.example.org; CERT_FILE="$base/cert.pem"; KEY_FILE="$base/cert.pem"; check_certificate) >/dev/null 2>&1; then exit 1; fi
[[ $(cat "$base/media/movies/file") == keep ]]
python3 - "$base" <<'PY'
import json, sys
from pathlib import Path
base = Path(sys.argv[1])
for mode in ('local', 'external', 'auto', 'own'):
    spec = json.loads((base / (mode+'.json')).read_text())
    services = spec['services']
    def bind(service, target):
        rows = [v for v in services[service]['volumes'] if v['target']==target]
        assert len(rows)==1, (service, target)
        return rows[0]
    def check(service, target, folder, ro=False):
        v = bind(service, target)
        assert v['source']==str(base/folder), (service, target)
        assert bool(v.get('read_only'))==ro
        assert not v.get('bind',{}).get('create_host_path')
    for key,folder in [('postgres','Postgres'),('redis','redis'),('cache','art cache'),('temp','tmp'),
                       ('backups','backups'),('coordinator/state','coordinator'),
                       ('usenet/downloads','nzb'),('torrent/downloads','bt')]:
        check('init','/state/'+key,folder)
    check('db','/var/lib/postgresql/data','Postgres')
    check('redis','/data','redis')
    check('usenet-downloader','/downloads','nzb')
    check('torrent-downloader','/downloads','bt')
    for service in ('backend','worker','coordinator','coordinator-runtime'):
        reader = service.startswith('coordinator')
        broker = service=='coordinator-runtime'
        for target,folder in [('cache','art cache'),('temp','tmp')]:
            check(service,'/'+target,folder,broker)
        check(service,'/library/movies','media/movies',True)
        check(service,'/library/music','My music',reader)
        check(service,'/library/shows','media/shows',reader)
        check(service,'/torrent-downloads','bt',reader)
        check(service,'/usenet-downloads','nzb',reader)
        if broker:
            check(service,'/state/coordinator/apps_state','coordinator/apps_state')
        else:
            check(service,'/state/coordinator','coordinator',not reader)
        env = services[service]['environment']
        if reader:
            assert 'COORDINATOR_HOST_STATE_DIR' not in env
            assert env['COORDINATOR_ALLOWED_MOUNT_PREFIXES']==str(base/'media/games')
        else:
            check(service,'/backups','backups')
            assert env['COORDINATOR_GAMES_LIBRARY_HOST']==str(base/'media/games')
            assert env['APP_URL']==('http://localhost:3010' if mode=='local' else 'https://media.example.org')
    assert all(not svc.get('devices') for k,svc in services.items() if not k.startswith('coordinator'))
    coordinator=services['coordinator']
    engine=services['coordinator-runtime']
    assert engine['devices']==coordinator['devices'] and engine['deploy']==coordinator['deploy']
    assert engine['environment']['NVIDIA_DRIVER_CAPABILITIES']=='utility'
    assert engine['runtime']==coordinator['runtime']=='nvidia'
    assert coordinator['environment']['NVIDIA_DRIVER_CAPABILITIES']=='compute,video,utility,graphics'
    drm={'/dev/dri/'+n for n in ('card1','card3','card4','renderD129','renderD131','renderD132')}
    assert {d['source'] for d in coordinator['devices']}==drm|{'/dev/nvidia7','/dev/nvidiactl'}
    assert all(d['permissions']=='rw' and d['source']==d['target'] for d in coordinator['devices'])
    assert coordinator['deploy']['resources']['reservations']['devices'][0]['device_ids']==['GPU-def2']
    assert services['frontend']['ports'][0]['host_ip']=='127.0.0.1'
    gw=services['link-gateway']
    expected={'80','443'} if mode=='auto' else {'443'} if mode=='own' else set()
    assert {str(p['published']) for p in gw.get('ports',[])} == expected
    assert all(p['target']!=443 for p in gw.get('ports',[]))
    assert {c['source'] for c in gw['configs']} == ({'link-gateway','https-site'} if expected else {'link-gateway'})
    if mode=='own':
        check('link-gateway','/run/streamarr-cert.pem','cert.pem',True)
        check('link-gateway','/run/streamarr-key.pem','key.pem',True)
    assert 'PRIVATE KEY' not in json.dumps(spec)
PY

# A nonterminal log must never receive a key. The interactive summary uses
# the same backend command as the wizard and never puts the key into a URL.
docker() { echo mock-private-output; }
print_summary >"$base/redirect"
! grep -q mock-private-output "$base/redirect" || exit 1
unset -f docker
if command -v script >/dev/null; then
    export installer
    cat > "$base/summary.sh" <<'SH'
source "$installer"
docker() { echo mock-private-output; }
print_summary
SH
    script -qec "bash '$base/summary.sh'" /dev/null >"$base/terminal"
    [[ $(grep -c mock-private-output "$base/terminal") == 1 ]]
    # Keep the interactive preview independent of any installation on the host.
    # shellcheck disable=SC2016
    {
        printf '%s\n' "$base/preview-install" "$base/preview-data"
        printf '\n%.0s' {1..32}
    } | script -qec 'cat "$installer" | bash -s -- --dry-run' /dev/null >"$base/dry-run"
    grep -q 'Preview complete' "$base/dry-run"
fi
echo 'Guided installer storage, GPU grants, private admin key and HTTPS modes passed'
