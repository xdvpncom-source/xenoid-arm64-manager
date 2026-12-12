"""Pure explicit composition of two selected entries; no activation or file IO."""
import hashlib,re

def need(v,c):
 if not v:raise ValueError('normal_entry_chain_'+c)
def sha(raw):return hashlib.sha256(raw).hexdigest()
def manifest_pin(entry):
 need(type(entry)is bytes,'selected_entry_bytes');rows=re.findall(br"^manifest_sha='([a-f0-9]{64})'$",entry,re.M);need(len(rows)==1,'one_selected_manifest_pin');return rows[0].decode()
def gate(template,host_sha,controller_sha):
 need(all(type(v)is str and re.fullmatch('[a-f0-9]{64}',v)for v in(host_sha,controller_sha)),'two_explicit_selected_entry_pins');need(template.count(b'@ENTRY_SHA@')==template.count(b'@CONTROLLER_ENTRY_SHA@')==1,'one_each_entry_binding');return template.replace(b'@ENTRY_SHA@',host_sha.encode()).replace(b'@CONTROLLER_ENTRY_SHA@',controller_sha.encode())
def compose(base,template,host_entry,controller_entry):
 need(sha(base)=='c2c2360479a159072c060be1d80746d80a58d8fbfadc5a1571f337d30ce50a7d','unchanged_base');manifest_pin(host_entry);manifest_pin(controller_entry);needle=b'set -euo pipefail\n';need(base.count(needle)==1,'one_base_entry');main=base.replace(needle,needle+b'\n'+gate(template,sha(host_entry),sha(controller_entry))+b'\n',1)
 return {'install.sh':main,'xenoid-functional-install.sh':host_entry,'xenoid-functional-controller-install.sh':controller_entry}
