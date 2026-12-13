#!/system/bin/sh
# Collect six independent results. Run in an isolated directory containing only verified probes.
set -eu
cd "$(dirname "$0")"
driver=/vendor/lib64/hw/vulkan.lvp.so
digest() {
    hash=$(sha256sum "$1") || return 1
    printf "%s" "${hash%% *}"
}
[ -f ./ahb ] && [ ! -L ./ahb ] && [ "$(digest ./ahb)" = "38bbef1cf286025ab9087da502be370518f43be1cec99ae33ffc513136903027" ] || exit 65
[ -f ./astc ] && [ ! -L ./astc ] && [ "$(digest ./astc)" = "c46a6a63f151bd4f42307e8a4822a68588ad84e562caf752eb0d8e58d4f09d40" ] || exit 65
[ -f ./attachments ] && [ ! -L ./attachments ] && [ "$(digest ./attachments)" = "bf48d5c9e772ea32dd7f4f5d93cf11ce2bdbc09f0bafa68ae2b8d9c91fa8eb21" ] || exit 65
[ -f ./layout ] && [ ! -L ./layout ] && [ "$(digest ./layout)" = "a477a99fd94c7f4ee4fed4e313af81c98a89403699189c6b5a0a3e74ee0e3ee7" ] || exit 65
[ -f ./subpass ] && [ ! -L ./subpass ] && [ "$(digest ./subpass)" = "7ca8c58270a0050bcc5a7f01c82227b7e6ae81fd45bb98a5dccaa95dc21090a5" ] || exit 65
[ -f ./transfer ] && [ ! -L ./transfer ] && [ "$(digest ./transfer)" = "cb87d7f1dd5db87097e07febc4f109be8c3663839602b477e1d99829233edfa6" ] || exit 65
before=$(digest "$driver")
printf '{"beforeSha256":"%s","probes":{' "$before"
comma=""
for probe in layout transfer attachments ahb subpass astc; do
    rc=0
    data=$("./$probe") || rc=$?
    [ -n "$data" ] || exit 66
    printf '%s"%s":{"exit":%s,"result":%s}' "$comma" "$probe" "$rc" "$data"
    comma=,
done
after=$(digest "$driver")
printf '},"afterSha256":"%s"}\n' "$after"
