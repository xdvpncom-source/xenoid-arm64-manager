"""Pure exact scrcpy3.3.4 source transform; no build/install/runtime action."""
import hashlib
ORIGINAL_SHA='864f2e0dc39343d0f7c4bbab9097480b8e417971e6631f223a365909571967d8'
CANDIDATE_SHA='9d8e9d7a18fcabbfeefc950e7aeed198bec3b4bab10bca5cd45185f093a54178'
BEFORE='    bool ok = sc_thread_create(&timeout->thread, run_timeout, "scrcpy-timeout",\n                               timeout);\n    if (!ok) {\n        LOGE("Timeout: could not start thread");\n        return false;\n    }\n\n    timeout->deadline = deadline;\n\n    assert(cbs && cbs->on_timeout);\n    timeout->cbs = cbs;\n    timeout->cbs_userdata = cbs_userdata;\n\n'
AFTER='    timeout->deadline = deadline;\n\n    assert(cbs && cbs->on_timeout);\n    timeout->cbs = cbs;\n    timeout->cbs_userdata = cbs_userdata;\n\n    bool ok = sc_thread_create(&timeout->thread, run_timeout, "scrcpy-timeout",\n                               timeout);\n    if (!ok) {\n        LOGE("Timeout: could not start thread");\n        return false;\n    }\n\n'
def source(original):
 if type(original)is not str or hashlib.sha256(original.encode()).hexdigest()!=ORIGINAL_SHA or original.count(BEFORE)!=1:
  raise ValueError('scrcpy334_exact_original_timeout_source_required')
 result=original.replace(BEFORE,AFTER,1)
 if result.count(AFTER)!=1 or result.replace(AFTER,BEFORE,1)!=original or hashlib.sha256(result.encode()).hexdigest()!=CANDIDATE_SHA:
  raise ValueError('scrcpy334_exact_publication_only_inverse_required')
 return result
