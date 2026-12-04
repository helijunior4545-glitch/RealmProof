#!/usr/bin/env bash
set -euo pipefail

fail() {
  printf '%s\n' "$*" >&2
  exit 1
}

if [[ ${1:-} == --help ]]; then
  printf '%s\n' 'Uso: bash tools/deploy_onyx_report.sh [--deploy] [DIRETÓRIO_DO_KEYBASE NOME_DA_CHAVE]' \
    'Sem --deploy, apenas verifica e simula.' \
    'Sem argumentos de chave, usa REALMPROOF_ONYX_KEY_HOME e REALMPROOF_ONYX_KEY_NAME.' \
    'O destino padrão é verification/v3. Ajuste REALMPROOF_REALM_VERSION se necessário.'
  exit 0
fi

deploy=false
if [[ ${1:-} == --deploy ]]; then
  deploy=true
  shift
fi
(( $# == 0 || $# == 2 )) || fail 'Execute com --help para consultar o uso.'
keybase=${1:-${REALMPROOF_ONYX_KEY_HOME:-}}
key=${2:-${REALMPROOF_ONYX_KEY_NAME:-}}
version=${REALMPROOF_REALM_VERSION:-v3}

[[ -d "$keybase" && -n "$key" && "$key" != -* ]] ||
  fail 'Informe o diretório existente do keybase e o nome da chave do assinador do Studio.'
[[ "$version" =~ ^v[1-9][0-9]*$ ]] || fail 'Versão inválida. Use um nome como v3 ou v4.'
for tool in gnokey curl python3; do
  command -v "$tool" >/dev/null || fail "Instale $tool antes de executar."
done
repo_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
source_file="$repo_dir/realms/verification/verification.gno"
[[ -f "$source_file" ]] || fail 'O código do realm não foi encontrado neste checkout do RealmProof.'

address=$(gnokey list -home "$keybase" | python3 -c '
import re, sys
name = re.escape(sys.argv[1])
pattern = rf"\s*\d+\. {name} \([^)]*\) - addr: (g1[a-z0-9]{{38}}) pub: "
matches = [m.group(1) for line in sys.stdin if (m := re.match(pattern, line))]
if len(matches) != 1:
    sys.exit("Não foi possível encontrar um endereço público para essa chave no keybase.")
print(matches[0])
' "$key")
rpc=https://rpc.onyx.testnets.gno.land
realm="gno.land/r/$address/verification/$version"
public_url="https://onyx.testnets.gno.land/${realm#gno.land/}"

curl -fsS --max-time 15 "$rpc/status" | python3 -c '
import json, sys
result = json.load(sys.stdin)["result"]
if result["node_info"]["network"] != "onyx-1" or result["sync_info"]["catching_up"]:
    sys.exit("O RPC não confirma uma Onyx sincronizada.")
'
printf 'Chave: %s\nRealm: %s\n' "$address" "$realm"

print_config() {
  printf '\nRealm verificado: %s\n\nREALMPROOF_ONYX_REPORT_REALM=%s\n' "$public_url" "$realm"
  printf 'Configure a variável no Studio e no serviço privado de assinatura, se houver.\n'
}

verify_realm() {
  local source_reply rendered
  source_reply=$(gnokey query vm/qfile -remote "$rpc" -data "$realm/verification.gno" 2>/dev/null) || return 1
  [[ "${source_reply#*$'\ndata: '}" == "$(cat "$source_file")" ]] || return 2
  rendered=$(gnokey query vm/qrender -remote "$rpc" -data "$realm:" 2>/dev/null) || return 1
  [[ "$rendered" == *"# RealmProof Evidence Registry"* ]]
}

if verify_realm; then
  print_config
  exit 0
else
  lookup_status=$?
  if [[ "$lookup_status" == 2 ]]; then
    fail 'Já existe código diferente nesse endereço. Escolha outra REALMPROOF_REALM_VERSION.'
  fi
fi

stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
cp -- "$source_file" "$stage/verification.gno"
printf 'module = "%s"\ngno = "0.9"\n' "$realm" > "$stage/gnomod.toml"

command_args=(maketx addpkg -home "$keybase" -pkgpath "$realm" -pkgdir "$stage"
  -gas-fee 50000ugnot -gas-wanted 50000000 -chainid onyx-1 -remote "$rpc" -broadcast=true)

printf '\nSimulando implantação na Onyx.\n'
if ! gnokey "${command_args[@]}" -simulate only "$key"; then
  fail "Simulação interrompida. Confira o motivo acima e o saldo de teste em https://onyx.testnets.gno.land/faucet."
fi
if [[ "$deploy" != true ]]; then
  printf '\nSimulação concluída. Para publicar, execute novamente com --deploy.\n'
  exit 0
fi

printf '\nConfira o custo exibido. Digite PUBLICAR para transmitir a transação: '
read -r confirmation || fail 'Confirmação indisponível.'
[[ "$confirmation" == PUBLICAR ]] || fail 'Publicação cancelada.'
gnokey "${command_args[@]}" -simulate test "$key"

for attempt in 1 2 3 4 5; do
  if verify_realm; then
    print_config
    exit 0
  fi
  if (( attempt < 5 )); then sleep 3; fi
done
fail "Transação enviada, mas o realm ainda não foi verificado. Consulte $public_url e rode novamente sem --deploy."
