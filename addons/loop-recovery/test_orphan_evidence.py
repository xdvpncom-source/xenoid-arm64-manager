import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location('orphan_app_evidence', Path(__file__).with_name('orphan_app.py'))
M = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(M)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()).hexdigest()


class FakeH:
    OBSERVATION_SCHEMA = 'dev.xenoid.native-identity-observation/v1'
    REQUEST_SCHEMA = 'dev.xenoid.native-identity-request/v1'
    digest = staticmethod(digest)
    def __init__(self, path):
        self.path = path
        self.docs = {}
    def _recovery_database(self, folder):
        info = self.path.stat()
        return self.path, (info.st_dev, info.st_ino)
    def _configuration(self, row):
        cfg = json.loads(row['config'])
        M.need(cfg['run_id'] == row['id'], 'fixture_cfg_invalid')
        return cfg
    def _configuration_binding(self, cfg, n):
        return {'device_id': n, 'instance_id': cfg['instance_id'], 'resource_tag': cfg['resource_tag'],
                'container_id': cfg['expected_container_id']}
    def run_folder(self, folder, run, create=False):
        M.need(create is False, 'unexpected_creation')
        return Path(folder) / 'identity-reservations' / run
    def read(self, path):
        M.need(str(path) in self.docs, 'fixture_missing_document')
        return copy.deepcopy(self.docs[str(path)])
    def verified(self, doc, field):
        M.need(doc.get(field) == digest({k:v for k,v in doc.items() if k != field}), 'fixture_digest_changed')
        return doc
    def active_request(self, root, run):
        active = self.read(root/'active.json')
        req = self.verified(self.read(root/active['path']), 'request_sha256')
        M.need(req['run_id'] == run and req['request_sha256'] == active['sha256'], 'fixture_active_changed')
        return active, req
    def _recovery_ack(self, path, request):
        if str(path) not in self.docs:
            return None
        ack = self.read(path)
        M.need(all(ack.get(k) == request.get(k) for k in ('request_sha256','native_transaction','target_sha256','attempt','operation_key')), 'fixture_ack_changed')
        return ack
    def location_sidecar(self, sidecar, target=None):
        M.need(isinstance(sidecar, dict), 'fixture_sidecar_missing')
        M.need(sidecar['profileDigest'] == sidecar['profile']['identityDigest']
               == digest({k:v for k,v in sidecar['profile'].items() if k != 'identityDigest'}), 'fixture_location_digest_changed')
        if target is not None:
            M.need(sidecar['simEpoch'] == target['simEpoch'] and sidecar['profileDigest'] == target['locationProfileDigest'], 'fixture_location_target_changed')
        return sidecar
    def values_from_target(self, target, loc):
        s=target['stable']
        return {'android_id':s['androidId'],'serial':s['serial'],'imei':s['imei'],'imeisv':s['imeisv'],
                'boot_id':target['bootId'],'bluetooth_address':target['bluetoothAddress'].upper(),
                'hostname':target['hostname'],'device_name':target['deviceName'],'statfs_fsid':target['statfsFsid'],
                'drm_device_unique_id':target['drmDeviceUniqueId'],**loc['profile']['sim']}


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)/'1';self.folder.mkdir()
        self.db = self.folder/'runs.db'
        self.h=FakeH(self.db)
        self.old='1'*32;self.current='2'*32;self.operation='3'*32
        common={'instance_id':'12345678-1234-4234-9234-123456789abc','resource_tag':'a'*12,
                'expected_container_id':'b'*64,'shared_app':True,'identity_reservations':True,'verify_apk':True,'source':'synthetic old source'}
        self.cfg={**common,'run_id':self.current}
        self.old_cfg={**common,'run_id':self.old}
        self.binding=self.h._configuration_binding(self.cfg,1)
        stable={'androidId':'abcdef0123456789','serial':'SERIAL','imei':'123456789012345','imeisv':'01'}
        profile={'schema':'dev.xenoid.cellular-profile/v2','sim':{'imsi':'111','iccid':'222','msisdn':'333'}}
        pd=digest(profile);profile['identityDigest']=pd
        self.sidecar={'simEpoch':'c'*32,'country':'US','profile':profile,'profileDigest':pd}
        self.target={'stable':stable,'stableDigest':digest(stable),'bootId':'00000000-0000-4000-8000-000000000001',
                     'bluetoothAddress':'AA:BB:CC:DD:EE:FF','hostname':'device','deviceName':'device',
                     'statfsFsid':'0123','drmDeviceUniqueId':'d'*64,'simEpoch':'c'*32,'locationProfileDigest':pd}
        self.journal={'schema':'dev.xenoid.device-regenerate/v3','phase':'committed','instanceId':common['instance_id'],
                      'before':{'containerId':'b'*64},'target':self.target,'transactionId':'4'*32}
        self.context={'scenario_sha256':hashlib.sha256(common['source'].encode()).hexdigest(),'profile_plan_sha256':None}
        self.values=self.h.values_from_target(self.target,self.sidecar)
        self.request={'schema':self.h.REQUEST_SCHEMA,'phase':'finalize','run_id':self.old,'binding':self.binding,
                      'operation_key':self.operation,'native_state':self.journal,'native_transaction':'4'*32,
                      'target':self.target,'target_sha256':digest(self.target),'context':self.context,'values':self.values,
                      'location_sidecar':self.sidecar,'attempt':0}
        self.request['request_sha256']=digest(self.request)
        self.root=self.h.run_folder(self.folder,self.old)
        relative=hashlib.sha256(self.operation.encode()).hexdigest()+'/attempt-0.finalize.json'
        self.qpath=self.root/relative
        self.h.docs[str(self.root/'active.json')]={'path':relative,'sha256':self.request['request_sha256']}
        self.h.docs[str(self.qpath)]=copy.deepcopy(self.request)
        self.h.docs[str(self.qpath.parent/'owner.json')]={k:self.request[k]for k in('binding','run_id','operation_key','native_transaction','context')}
        self.ackpath=self.qpath.with_suffix('.ack.json')
        self.h.docs[str(self.ackpath)]={**{k:self.request[k]for k in('request_sha256','native_transaction','target_sha256','attempt','operation_key')},'decision':'finalized'}
        obs={'schema':self.h.OBSERVATION_SCHEMA,'run_id':self.old,'binding':self.binding,'values':self.values,
             'build':{'model':'Pixel 6a','device':'bluejay','fingerprint':'synthetic'},'captured_at':1}
        obs['proof_sha256']=digest(obs);self.obspath=self.root/'observation.json';self.h.docs[str(self.obspath)]=obs
        self.receipt={'status':'committed','binding':{k:self.binding[k]for k in('instance_id','resource_tag','container_id')},
                      'completed_at':'2026-12-19T13:00:00+00:00','native_journal':self.journal,
                      'identity_reservation_context':self.context,'result':{'ok':True,'phase':'committed','runtimeOnly':True,
                       'containerRecreated':False,'stable_digest_after':digest(stable)}}
        self.identity={'schema':'dev.xenoid.device-identity/v1','instanceId':common['instance_id'],'stable':stable,
                       'active':{'phase':'applied','containerEpoch':hashlib.sha256(b'xenoid-device-epoch/v1\0'+b'b'*64).hexdigest(),'bootId':self.target['bootId']},
                       'pending':None,'pendingStable':None}
        self.location={'pending':None,'simEpoch':'c'*32,'active':{'country':'US','simEpoch':'c'*32,'profileDigest':pd},
                       'profiles':{'US':{'simEpoch':'c'*32,'profileDigest':pd,'profile':profile}}}
        with sqlite3.connect(self.db)as db:
            db.executescript('CREATE TABLE runs(id TEXT,config TEXT,current INTEGER); CREATE TABLE regeneration_receipts(run_id TEXT,iteration INTEGER,operation_key TEXT,document TEXT);')
            db.executemany('INSERT INTO runs VALUES(?,?,?)',[(self.old,json.dumps(self.old_cfg),0),(self.current,json.dumps(self.cfg),1)])
            db.execute('INSERT INTO regeneration_receipts VALUES(?,?,?,?)',(self.old,13,self.operation,json.dumps(self.receipt)))
    def tearDown(self):self.tmp.cleanup()
    def expected(self):return M.expected(self.h,self.folder,self.cfg,self.identity,self.location)
    def test_exact_genuine_chain_returns_all13_and_private_witness(self):
        values,build,witness=self.expected()
        self.assertEqual(values,self.values);self.assertEqual(len(values),13)
        self.assertEqual(witness['receipt_iteration'],13);self.assertEqual(build['device'],'bluejay')
        self.assertNotIn('android_id',witness)
    def test_pending_same_owner_receipt_refused(self):
        pending={**self.receipt,'status':'pending'}
        with sqlite3.connect(self.db)as db:db.execute('INSERT INTO regeneration_receipts VALUES(?,?,?,?)',(self.old,14,'5'*32,json.dumps(pending)))
        with self.assertRaisesRegex(M.RetainedIdentityRefused,'pending_receipt'):self.expected()
    def test_latest_tie_refused(self):
        with sqlite3.connect(self.db)as db:db.execute('INSERT INTO regeneration_receipts VALUES(?,?,?,?)',(self.old,14,'5'*32,json.dumps(self.receipt)))
        with self.assertRaisesRegex(M.RetainedIdentityRefused,'ambiguous'):self.expected()
    def test_missing_final_ack_refused(self):
        del self.h.docs[str(self.ackpath)]
        with self.assertRaisesRegex(M.RetainedIdentityRefused,'ack_missing'):self.expected()
    def test_cached_values_cannot_be_substituted(self):
        obs=self.h.docs[str(self.obspath)];obs['values']={**obs['values'],'android_id':'changed'};obs['proof_sha256']=digest({k:v for k,v in obs.items()if k!='proof_sha256'})
        with self.assertRaisesRegex(M.RetainedIdentityRefused,'values13_changed'):self.expected()
    def test_current_stable_change_refused(self):
        self.identity['stable']={**self.identity['stable'],'serial':'OTHER'}
        with self.assertRaisesRegex(M.RetainedIdentityRefused,'stable_changed'):self.expected()
    def test_current_boot_change_refused(self):
        self.identity['active']['bootId']='other'
        with self.assertRaisesRegex(M.RetainedIdentityRefused,'boot_changed'):self.expected()
    def test_sim_epoch_change_refused(self):
        self.location['simEpoch']='f'*32
        with self.assertRaisesRegex(M.RetainedIdentityRefused,'location_state_changed'):self.expected()
    def test_newest_receipt_not_replaced_by_older_matching_one(self):
        newer={**self.receipt,'completed_at':'2026-12-19T13:01:00+00:00'}
        with sqlite3.connect(self.db)as db:db.execute('INSERT INTO regeneration_receipts VALUES(?,?,?,?)',(self.old,14,'5'*32,json.dumps(newer)))
        with self.assertRaisesRegex(M.RetainedIdentityRefused,'final_request_changed'):self.expected()
    def test_original_config_source_change_refused(self):
        old={**self.old_cfg,'source':'tampered'}
        with sqlite3.connect(self.db)as db:db.execute('UPDATE runs SET config=? WHERE id=?',(json.dumps(old),self.old))
        with self.assertRaisesRegex(M.RetainedIdentityRefused,'source_context_changed'):self.expected()


if __name__=='__main__':unittest.main()
