"""One reviewed controller method; inserted into its existing namespace."""

def _terminal_successor_handoff(self, row, item):
    """Retire one stopped predecessor without accepting its pending identity.

    A queued replacement cannot reach the host until this row is ingested.
    The host proves the old worker stopped with its recovery receipt intact;
    only the successor's normal fresh-read recovery may reserve or finalize.
    """
    proof = item.get("identity_terminal_handoff")
    fields = {"schema", "original_run", "original_iteration", "original_state",
              "original_config_sha256", "operation_key", "receipt_sha256", "request_sha256",
              "binding", "worker", "native_journal_sha256", "proof_sha256"}
    pre_request = isinstance(proof, dict) and proof.get("schema") == "dev.xenoid.native-identity-pre-request-handoff/v1"
    pre_owner = isinstance(proof, dict) and proof.get("schema") == "dev.xenoid.native-identity-pre-owner-handoff/v1"
    if pre_request:
        fields = fields | {"pre_request"}
    elif pre_owner:
        fields = fields | {"pre_owner"}
    if (not isinstance(proof, dict) or set(proof) != fields
            or proof.get("schema") not in {"dev.xenoid.native-identity-terminal-handoff/v1", "dev.xenoid.native-identity-pre-request-handoff/v1",
                "dev.xenoid.native-identity-pre-owner-handoff/v1"}
            or item.get("state") not in TERMINAL
            or proof.get("original_state") != item.get("state")
            or proof.get("original_run") != row["run_id"]
            or type(proof.get("original_iteration")) is not int
            or proof["original_iteration"] < 0
            or proof["original_iteration"] != item.get("iteration")
            or any(item.get(k) != row[k] for k in
                   ("run_id", "device_id", "instance_id", "resource_tag", "script_id", "version"))
            or proof.get("proof_sha256") != self._identity_digest(
                {k: v for k, v in proof.items() if k != "proof_sha256"})):
        raise RemoteError("Terminal identity handoff proof changed")
    for key in ("original_config_sha256", "receipt_sha256", "request_sha256", "proof_sha256"):
        if not isinstance(proof[key], str) or not re.fullmatch(r"[0-9a-f]{64}", proof[key]):
            raise RemoteError("Terminal identity handoff digest invalid")
    if (proof["native_journal_sha256"] is not None and
            (not isinstance(proof["native_journal_sha256"], str)
             or not re.fullmatch(r"[0-9a-f]{64}", proof["native_journal_sha256"]))):
        raise RemoteError("Terminal identity journal proof invalid")
    worker = proof["worker"]
    if (not isinstance(worker, dict)
            or set(worker) != {"unit", "pid", "control_pid", "active_state", "sub_state"}
            or worker["unit"] != f'xenoid-panel-script@{row["device_id"]}.service'
            or type(worker["pid"]) is not int or worker["pid"] != 0
            or type(worker["control_pid"]) is not int or worker["control_pid"] != 0
            or (worker["active_state"], worker["sub_state"]) not in
               {("inactive", "dead"), ("failed", "failed")}):
        raise RemoteError("Terminal identity worker is not stopped")
    request = item.get("identity_request")
    previous_operation = proof["operation_key"]
    if pre_request or pre_owner:
        pending = proof["pre_request" if pre_request else "pre_owner"]
        pending_fields = {"context_sha256", "before_digest", "active_operation_key",
                          "active_iteration", "active_receipt_sha256"}
        pending_digests = {"context_sha256", "before_digest", "active_receipt_sha256"}
        if pre_request:
            pending_fields |= {"owner_sha256", "native_transaction"}
            pending_digests |= {"owner_sha256"}
        else:
            pending_fields |= {"empty_directory_sha256"}
            pending_digests |= {"empty_directory_sha256"}
        if (not isinstance(pending, dict) or set(pending) != pending_fields
                or any(not isinstance(pending.get(key), str) or not re.fullmatch(r"[0-9a-f]{64}", pending[key])
                       for key in pending_digests)
                or not isinstance(pending.get("active_operation_key"), str)
                or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,200}", pending["active_operation_key"])
                or pending["active_operation_key"] == proof["operation_key"]
                or type(pending.get("active_iteration")) is not int
                or not 0 <= pending["active_iteration"] < proof["original_iteration"]
                or proof["native_journal_sha256"] is not None
                or not isinstance(request, dict) or request.get("phase") != "finalize"
                or pending["before_digest"] != (request.get("target") or {}).get("stableDigest")
                or pre_request and (not isinstance(pending.get("native_transaction"), str)
                    or not re.fullmatch(r"[0-9a-f]{32}", pending["native_transaction"])
                    or pending["native_transaction"] == request.get("native_transaction"))):
            raise RemoteError("Pre-request identity handoff proof changed" if pre_request
                              else "Pre-owner identity handoff proof changed")
        # The preceding finalize must be the fully committed ledger head,
        # with all 13 values and no reserved transaction. The new pending
        # operation receives no reserve, finalize or ACK through this path.
        self._terminal_identity_replay(row, item)
        previous_operation = pending["active_operation_key"]
    binding = proof["binding"]
    expected_binding = {"device_id": row["device_id"], "instance_id": row["instance_id"],
                        "resource_tag": row["resource_tag"],
                        "container_id": row["startup_container_id"] or row["identity_container_id"]}
    if (binding != expected_binding or not isinstance(request, dict)
            or request.get("schema") != "dev.xenoid.native-identity-request/v1"
            or request.get("run_id") != row["run_id"] or request.get("binding") != binding
            or request.get("phase") not in {"reserve", "finalize"}
            or request.get("operation_key") != previous_operation
            or not isinstance(proof["operation_key"], str)
            or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,200}", proof["operation_key"])
            or request.get("request_sha256") != proof["request_sha256"]
            or request["request_sha256"] != self._identity_digest(
                {k: v for k, v in request.items() if k != "request_sha256"})):
        raise RemoteError("Terminal identity request changed")
    with self.storage.connection() as db:
        current_old = db.execute("SELECT * FROM device_script_runs WHERE run_id=?", (row["run_id"],)).fetchone()
        successor = db.execute("SELECT * FROM device_script_runs WHERE host_id=? AND device_id=? AND is_current=1",
                               (row["host_id"], row["device_id"])).fetchall()
        if (current_old is None or current_old["is_current"] or current_old["desired"] != "stop"
                or current_old["phase"] not in {"tracking", "draining"}
                or any(current_old[k] != row[k] for k in
                       ("host_id", "device_id", "instance_id", "resource_tag", "script_id", "version",
                        "startup_container_id", "identity_container_id"))
                or len(successor) != 1):
            raise RemoteError("Terminal identity predecessor changed")
        next_run = successor[0]
        if (next_run["run_id"] == row["run_id"] or next_run["desired"] != "run"
                or next_run["phase"] != "new" or next_run["state"] != "queued"
                or any(next_run[k] != row[k] for k in ("host_id", "device_id", "instance_id", "resource_tag"))
                or (next_run["startup_container_id"] or next_run["identity_container_id"]) not in
                   (None, binding["container_id"])):
            raise RemoteError("Terminal identity queued successor changed")
        old_source = db.execute("SELECT source FROM device_script_versions WHERE script_id=? AND version=?",
                                (row["script_id"], row["version"])).fetchone()
        next_source = db.execute("SELECT source FROM device_script_versions WHERE script_id=? AND version=?",
                                 (next_run["script_id"], next_run["version"])).fetchone()
        if (old_source is None or next_source is None
                or not self.storage.vault.decrypt(next_source[0]).decode("utf-8")
                or not isinstance(request.get("context"), dict)
                or request["context"].get("scenario_sha256") !=
                   hashlib.sha256(self.storage.vault.decrypt(old_source[0])).hexdigest()):
            raise RemoteError("Terminal identity source changed")
    host = self.storage.get_host(row["host_id"], private=True)
    devices = host.get("devices") if isinstance(host, dict) else None
    matches = [d for d in devices if d.get("id") == row["device_id"]] if isinstance(devices, list) else []
    if (len(matches) != 1 or matches[0].get("status") != "running"
            or any(matches[0].get(k) != binding[k] for k in ("instance_id", "resource_tag", "container_id"))):
        raise RemoteError("Terminal identity handoff inventory changed")
