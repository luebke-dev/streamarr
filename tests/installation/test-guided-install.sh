#!/usr/bin/env bash
# Exercise the exact bundled payload, Compose merges and simulated host inventory.
set -euo pipefail
installer=${1:?bundled installer}
base=${2:?test scratch directory}/guided
mkdir -p "$base"/{media/movies,fixtures}
# shellcheck source=../../deployment/streamarr.sh
source "$installer"
unset COMPOSE_FILE COMPOSE_ENV_FILES COMPOSE_PROFILES IMAGE_TAG COMPOSE_PROJECT_NAME
printf 'keep' > "$base/media/movies/file"
INSTALL_DIR="$base/install"
STATE_ROOT="$base/state"
printf '%s\n' '' '' y "$base/Postgres" "$base/redis" "$base/art cache" "$base/tmp" \
    "$base/nzb" "$base/bt" "$base/lightrays" "$base/backups" n "$base/media" y \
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
lspci() { :; }
nvidia-smi() { printf '%s\n' '00000000:03:00.0, GPU-abc1, Test card one' '00000000:04:00.0, GPU-def2, Test card two'; }
docker() { [[ $1 == info ]] && echo '{"nvidia":{}}'; }
GAMING=true
select_gpus "$sys" <<< $'y\nn\ny\ny' >"$base/gpus" 2>&1
[[ ${#gpu_names[@]} == 3 && ${#nvidia[@]} == 1 && ${nvidia[0]} == GPU-def2 ]]
grep -q 'Unavailable' "$base/gpus"
unset -f docker lspci nvidia-smi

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
                       ('backups','backups'),('lightrays/state','lightrays'),
                       ('usenet/downloads','nzb'),('torrent/downloads','bt')]:
        check('init','/state/'+key,folder)
    check('db','/var/lib/postgresql/data','Postgres')
    check('redis','/data','redis')
    check('usenet-downloader','/downloads','nzb')
    check('torrent-downloader','/downloads','bt')
    for service in ('backend','worker','lightrays'):
        reader = service=='lightrays'
        for target,folder in [('cache','art cache'),('temp','tmp')]:
            check(service,'/'+target,folder)
        check(service,'/library/movies','media/movies',True)
        check(service,'/library/music','My music',reader)
        check(service,'/library/shows','media/shows',reader)
        check(service,'/torrent-downloads','bt',reader)
        check(service,'/usenet-downloads','nzb',reader)
        check(service,'/state/lightrays','lightrays',not reader)
        env = services[service]['environment']
        if reader:
            assert env['LIGHTRAYS_HOST_STATE_DIR']==str(base/'lightrays')
            assert env['LIGHTRAYS_ALLOWED_MOUNT_PREFIXES']==str(base/'media/games')
        else:
            check(service,'/backups','backups')
            assert env['LIGHTRAYS_GAMES_LIBRARY_HOST']==str(base/'media/games')
            assert env['APP_URL']==('http://localhost:3010' if mode=='local' else 'https://media.example.org')
    assert all(not svc.get('devices') for k,svc in services.items() if k!='lightrays')
    lr=services['lightrays']
    assert {d['source'] for d in lr['devices']}=={'/dev/dri/'+n for n in ('card1','card3','card4','renderD129','renderD131','renderD132')}
    assert lr['deploy']['resources']['reservations']['devices'][0]['device_ids']==['GPU-def2']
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
    # shellcheck disable=SC2016
    printf '\n%.0s' {1..32} | script -qec 'cat "$installer" | bash -s -- --dry-run' /dev/null >"$base/dry-run"
    grep -q 'Preview complete' "$base/dry-run"
fi
echo 'Guided installer storage, GPU grants, private admin key and HTTPS modes passed'
