"""No root, systemd, network or real Host access; exercise protected transaction logic."""
import hashlib
from datetime import datetime, timezone
import io
import importlib.util
import json
import os
import py_compile
from pathlib import Path
import tempfile
import subprocess
import sys
from unittest.mock import Mock, patch
import unittest

spec = importlib.util.spec_from_file_location('radio_adapter', Path(__file__).with_name('rrn-stage-listener-adapter.py'))
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)

from test_rrn_stage_listener_admission import candidate, SOURCE

MACHINE = 'a' * 32
SECOND_SOURCE = '2' * 40


class Runtime:
    def __init__(self):
        self.active = False
        self.healthy = True
        self.occupied = False
        self.starts = 0
        self.checks = []

    def host_id(self):
        return MACHINE

    def inspect(self):
        if self.occupied:
            raise adapter.Refused('foreign port')
        return self.active

    def start(self):
        if not self.active:
            self.active = True
            self.starts += 1

    def health(self, manifest):
        self.checks.append(manifest)
        if not self.active or not self.healthy:
            raise adapter.Refused('mock health failed')


class BoundedPublisherTests(unittest.TestCase):
    @staticmethod
    def publisher_guard():
        import textwrap
        workflow=Path(__file__).resolve().parents[1]/".github/workflows/signed-source-release.yml"
        code=workflow.read_text().split("Verify the opt-in exact reviewed Radio merge before signing",1)[1]
        code=code.split("<<'PY'\n",1)[1].split("\n          PY\n",1)[0]
        guard={"__name__":"guard"}
        exec(textwrap.dedent(code),guard)
        return guard

    def test_bounded_publisher_checks_full_delta(self):
        guard = self.publisher_guard()
        base,source="1"*40,"2"*40
        rows=b":100644 100644 "+b"3"*40+b" "+b"4"*40+b" M\0listener-web/src/app.css\0"
        old,new=b"  --radius: 0.9rem;\n",b"  --radius: 0.875rem;\n"
        parent=(source+" "+base).encode()
        def check(delta=rows,after=new,parents=parent):
            def git(*args):
                return {"rev-list":parents,"diff-tree":delta,
                        "cat-file":old if args[-1]=="3"*40 else after}[args[0]]
            guard["radius_delta"](git,base,source)
        check()
        guard["radius_delta"] = Mock()
        now = datetime(2026, 12, 14, tzinfo=timezone.utc)
        start = datetime(2026, 12, 13, tzinfo=timezone.utc)
        review = guard["reviewed_successor"]
        for result in ([], [{}, {}]):
            with self.assertRaises(ValueError):
                review(None, lambda _: result, base, source, start, now, "")
        guard["reviewed_merge"] = Mock()
        guard["reviewed_ci"] = Mock(return_value=True)
        match = dict(number=55,head={"sha":"3"*40},merged_at="2026-12-13T03:00:00Z")
        self.assertTrue(review(lambda *_:b"4"*40, lambda _:[match], base, source, start, now, ""))
        guard["reviewed_ci"].assert_called_once()
        self.assertEqual(guard["reviewed_merge"].call_args.args[2:4], (start, now))
        guard = self.publisher_guard()
        for bad in (dict(delta=rows+rows),dict(delta=rows.replace(b"100644",b"100755")),
                    dict(after=old.replace(b"0.9",b"0.90")),dict(after=new+b"body{}\n"),
                    dict(after=new.replace(b"0.875",b"0.4")),dict(parents=parent+b" "+b"9"*40)):
            with self.assertRaises(ValueError):
                check(**bad)


    def publisher_fixture(self):
        guard = self.publisher_guard()
        clock = lambda: datetime(2026, 12, 14, 13, tzinfo=timezone.utc)
        env = dict(RADIO_AUTO_RELEASE="true", RADIO_PR_ISSUED_AT="2026-12-14T12:00:00Z",
                   RADIO_PR_EXPIRES_AT="2026-12-14T14:00:00Z", GITHUB_EVENT_NAME="push",
                   GITHUB_RUN_ATTEMPT="1", GITHUB_REF="refs/heads/main", GITHUB_ACTOR="yiwssx",
                   GITHUB_TRIGGERING_ACTOR="yiwssx", GITHUB_ACTOR_ID="48784420", GITHUB_SHA="2"*40)
        event = dict(before="1"*40, after=env["GITHUB_SHA"], repository=dict(id=1452579160),
                     sender=dict(id=48784420), ref=env["GITHUB_REF"], forced=False, deleted=False)
        guard["reviewed_successor"] = Mock(return_value=True)
        api = Mock(side_effect=lambda _: dict(object=dict(sha=event["after"])))
        return guard, env, event, clock, api

    def test_recurring_publisher_requires_live_grant_without_per_release_pins(self):
        guard, env, event, clock, api = self.publisher_fixture()
        check = guard["authorize_push"]
        check(env, event, None, api, clock)
        env["GITHUB_SHA"] = event["after"] = "3"*40
        event["before"] = "2"*40
        check(env, event, None, api, clock)
        self.assertEqual(guard["reviewed_successor"].call_count, 2)
        for change in (
            dict(RADIO_AUTO_RELEASE="false"), dict(RADIO_AUTO_RELEASE=""),
            dict(RADIO_PR_ISSUED_AT=""), dict(RADIO_PR_EXPIRES_AT=""),
            dict(RADIO_PR_EXPIRES_AT="2026-12-14T13:00:00Z"),
            dict(RADIO_PR_ISSUED_AT="2026-12-14T13:00:01Z"),
            dict(RADIO_PR_EXPIRES_AT="2026-12-15T12:00:01Z"),
            dict(RADIO_PR_EXPIRES_AT="2026-12-14T14:00:00+00:00"),
            dict(GITHUB_RUN_ATTEMPT="2"),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                check(dict(env, **change), event, None, api, clock)
        self.assertEqual(guard["reviewed_successor"].call_count, 2)

    def test_expiry_during_review_and_partial_exact_pins_cannot_pass(self):
        guard, env, event, clock, api = self.publisher_fixture()
        expires = datetime(2026, 12, 14, 14, tzinfo=timezone.utc)
        with self.assertRaises(ValueError):
            guard["authorize_push"](env, event, None, api, Mock(side_effect=[clock(), expires]))
        guard["reviewed_successor"].reset_mock()
        with self.assertRaises(ValueError):
            guard["authorize_push"](dict(env, RADIO_PR_HEAD="3"*40), event, None, api, clock)
        guard["reviewed_successor"].assert_not_called()


    def test_product_scope_validates_real_commit_and_full_tree_before_signing(self):
        _, env, event, clock, _ = self.publisher_fixture()
        guard = self.publisher_guard()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            def git(*args):
                return subprocess.check_output(["git", "-C", directory, *args])
            def commit(message):
                git("add", ".")
                git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                    "commit", "-qm", message)
                return git("rev-parse", "HEAD").strip().decode()
            git("init", "-q")
            app = root / "listener-web/src/App.svelte"
            app.parent.mkdir(parents=True)
            app.write_text("<p>Schedule</p>")
            base = commit("current listener")
            app.write_text("<p>Today's schedule</p>")
            lib = root / "listener-web/src/lib"
            lib.mkdir()
            (lib / "schedule-display.ts").write_text('export const label = "Today"')
            source = commit("listener schedule display")
            head = "4"*40
            run = 41
            tree = git("rev-parse", source+"^{tree}").strip().decode()
            repo = dict(id=1452579160, full_name="yiwssx/rcat-radio-network", private=False)
            responses = {
                "/commits/"+source+"/pulls?per_page=100": [dict(number=60, head=dict(sha=head))],
                "/pulls/60": dict(number=60, state="closed", merged=True, draft=False,
                    merge_commit_sha=source, merged_by=dict(id=48784420),
                    merged_at="2026-12-14T12:01:00Z",
                    head=dict(sha=head, repo=repo), base=dict(ref="main", repo=repo)),
                "/git/commits/"+head: dict(sha=head, tree=dict(sha=tree)),
                "/actions/workflows/418090119/runs?head_sha="+head+"&event=pull_request&per_page=10":
                    dict(total_count=1, workflow_runs=[dict(id=run, head_sha=head, event="pull_request",
                         workflow_id=418090119, repository=repo, head_repository=repo,
                         status="completed", conclusion="success")]),
                "/actions/runs/41/jobs?filter=latest&per_page=20": dict(total_count=1, jobs=[
                    dict(name="Check, test, build and package static listener", head_sha=head,
                         run_id=run, status="completed", conclusion="success")]),
                "/git/ref/heads/main": dict(object=dict(sha=source)),
            }
            env["GITHUB_SHA"] = source
            event.update(before=base, after=source)
            authorize = guard["authorize_push"]
            with self.assertRaises(ValueError):
                authorize(env, event, git, responses.__getitem__, clock)
            for scope in ("reviewed-product-v2", "unknown"):
                with self.assertRaises(ValueError):
                    authorize(dict(env, RADIO_RELEASE_SCOPE=scope), event, git,
                              responses.__getitem__, clock)
            env["RADIO_RELEASE_SCOPE"] = "reviewed-product-v1"
            authorize(env, event, git, responses.__getitem__, clock)
            with self.assertRaises(ValueError):
                authorize(dict(env, RADIO_PR_HEAD=head), event, git, responses.__getitem__, clock)
            for path, key, invalid in (
                ("/pulls/60", "merged_by", dict(id=123)),
                ("/git/commits/"+head, "tree", dict(sha="5"*40)),
                ("/git/ref/heads/main", "object", dict(sha="5"*40)),
            ):
                with self.subTest(path=path), patch.dict(responses[path], {key:invalid}):
                    with self.assertRaises(ValueError):
                        authorize(env, event, git, responses.__getitem__, clock)
            job = responses["/actions/runs/41/jobs?filter=latest&per_page=20"]["jobs"][0]
            with patch.dict(job, {"conclusion":"failure"}), self.assertRaises(ValueError):
                authorize(env, event, git, responses.__getitem__, clock)

            # Real Git raw records for the unprotected addition and removal, then
            # a protected mixed edit and a symlink (neither may reach API lookup).
            (lib / "schedule-display.ts").unlink()
            removed = commit("remove unused listener helper")
            guard["product_delta"](git, source, removed)
            app.write_text("<p>Next programme</p>")
            (root / "listener-web/package.json").write_text("{}")
            mixed = commit("listener plus dependency policy")
            with self.assertRaises(ValueError):
                guard["product_delta"](git, removed, mixed)
            (lib / "external.ts").symlink_to("/tmp/unreviewed")
            linked = commit("unsupported listener symlink")
            with self.assertRaises(ValueError):
                guard["product_delta"](git, mixed, linked)
            with self.assertRaises(ValueError):
                guard["product_delta"](git, base, removed)


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.root.chmod(0o755)
        for name, mode in [('inbox', 0o700), ('receipts', 0o700), ('transactions', 0o700), ('releases', 0o755)]:
            p = self.root / name
            p.mkdir()
            p.chmod(mode)
        self.put('lock', b'')
        self.put('target.json', adapter.json_bytes({
            'schema': 1, 'component': adapter.COMPONENT, 'machine_id': MACHINE,
            'port': adapter.PORT, 'unit': adapter.UNIT, 'root': str(adapter.ROOT),
        }))
        self.runtime = Runtime()
        self.now = 9000
        self.a = adapter.StageAdapter(self.root, os.getuid(), self.runtime, now=lambda: self.now)

    def put(self, name, content, mode=0o600):
        p = self.root / name
        p.write_bytes(content)
        p.chmod(mode)

    def admit(self, second=False):
        overrides = None
        if second:
            overrides = {'rcat-stage-profile.json': json.dumps({
                'schema': 1, 'component': adapter.COMPONENT, 'source_sha': SECOND_SOURCE
            }).encode(), 'assets/index.js': b'const offline = 2;'}
        stream, receipt = candidate(overrides)
        if second:
            receipt['source_sha'] = SECOND_SOURCE
        digest = receipt['archive_sha256']
        self.put('inbox/' + digest + '.tar.gz', stream.getvalue())
        self.put('approval.json', adapter.json_bytes(receipt))
        return receipt

    def auth(self, receipt, number, operation='activate', current=None, **overrides):
        q = {
            'schema': 1, 'component': adapter.COMPONENT, 'operation': operation,
            'request_id': f'{number:032x}', 'machine_id': MACHINE, 'source_sha': receipt['source_sha'],
            'archive_sha256': receipt['archive_sha256'], 'expected_current': current,
            'expected_previous': self.a.pointer('previous'),
            'expected_journal_request_id': self.a.journal()['request_id'] if self.a.journal() is not None else None,
            'not_after': self.now + 600
        }
        q.update(overrides)
        self.put('transaction.json', adapter.json_bytes(q))
        return q

    def run_action(self, action):
        with self.a.lock():
            return self.a.apply(action)

    def preflight(self):
        with self.a.lock():
            return self.a.preflight()

    def verify(self):
        with self.a.lock():
            return self.a.verify()

    def first(self):
        r = self.admit()
        self.auth(r, 1)
        self.run_action('activate')
        return r

    def poll(self):
        with self.a.lock():
            return self.a.poll_activation()

    def make_verified_custody(self, receipt):
        # Synthetic producer evidence only; no real signature, Host or token.
        intake = self.root / 'intake'
        policy_dir = self.root / 'policy'
        intake.mkdir(mode=0o700,exist_ok=True)
        policy_dir.mkdir(mode=0o700,exist_ok=True)
        policy = policy_dir / 'l3-intake.json'
        pin = {'source': receipt['source_sha'], 'run_id': 123, 'artifact_id': 456,
               'wrapper_digest': 'sha256:' + 'b'*64,
               'subject_digest': 'sha256:' + receipt['archive_sha256'], 'event': 'push'}
        stamp = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        value = {'kind': 'rcat.stage.l3.intake.v1', 'enabled': True,
                 'issued_at': stamp(self.now-10), 'expires_at': stamp(self.now+600),
                 'pending': {'radio': pin}}
        policy.write_bytes(adapter.json_bytes(value))
        policy.chmod(0o600)
        fingerprint = hashlib.sha256(json.dumps(pin, sort_keys=True, separators=(',', ':'),
                                     ensure_ascii=True, allow_nan=False).encode('ascii')).hexdigest()
        custody = intake / ('radio-' + fingerprint)
        custody.mkdir(mode=0o700)
        archive = self.root / 'inbox' / (receipt['archive_sha256'] + '.tar.gz')
        bundle = b'synthetic producer-verified bundle'
        evidence = {'kind': 'rcat.stage.l3.custody.v1', 'target': 'radio',
                    'pins_digest': 'sha256:' + fingerprint, 'source': pin['source'],
                    'run_id': pin['run_id'], 'artifact_id': pin['artifact_id'],
                    'subject_digest': pin['subject_digest'],
                    'bundle_digest': 'sha256:' + hashlib.sha256(bundle).hexdigest(),
                    'deployment_executed': False}
        for name, raw in ((adapter.admission.ARCHIVE, archive.read_bytes()),
                          ('bundle.jsonl', bundle), ('receipt.json', adapter.json_bytes(evidence))):
            p = custody / name
            p.write_bytes(raw)
            p.chmod(0o600)
        archive.unlink()
        self.addCleanup(patch.stopall)
        patch.object(adapter, 'INTAKE_POLICY', policy).start()
        patch.object(adapter, 'INTAKE_ROOT', intake).start()
        real_check = adapter.check_dir
        # The fixture is under world-writable /tmp, unlike actual root custody.
        def test_check(path, owner, mode=None):
            if path == self.root or self.root in path.parents:
                return real_check(path, owner, mode)
        patch.object(adapter, 'check_dir', side_effect=test_check).start()
        return custody, policy

    def poll_custody(self):
        with self.a.lock():
            return self.a.poll_activation(from_custody=True)

    def test_bounded_custody_uses_native_transaction_without_replacing_manual_approval(self):
        self.exercise_bounded_custody({})

    def test_exact_bounded_custody_preserves_native_transaction(self):
        self.exercise_bounded_custody({"source":SECOND_SOURCE,"tree":"f"*40})

    def test_recurring_successor_consumes_authorized_publisher_tooling_edge(self):
        self.exercise_bounded_custody({"source":SECOND_SOURCE,"tree":"f"*40},tooling=True)

    def test_component_successor_consumes_authorized_publisher_tooling_edge(self):
        self.exercise_bounded_custody({"source":SECOND_SOURCE,"tree":"f"*40},
                                      tooling="reviewed-component-v2")

    def test_exact_bounded_custody_refuses_source_mismatch_before_start(self):
        self.exercise_bounded_custody({"source":"3"*40,"tree":"f"*40}, error="candidate differs")

    def test_partial_exact_bounded_enrollment_refused(self):
        self.exercise_bounded_custody({"source":SECOND_SOURCE}, error="intake enrollment differs")

    def test_exact_bounded_enrollment_requires_lowercase_tree(self):
        self.exercise_bounded_custody({"source":SECOND_SOURCE,"tree":"F"*40},
                                      error="Invalid exact Radio enrollment")

    def test_exact_bounded_enrollment_refuses_baseline_source(self):
        self.exercise_bounded_custody({"source":SOURCE,"tree":"f"*40},
                                      error="Invalid exact Radio enrollment")

    def test_measure_exact_candidate_is_read_only(self):
        self.exercise_bounded_custody({"source":SECOND_SOURCE,"tree":"f"*40}, measure=True)

    def test_measure_refuses_legacy_enrollment(self):
        self.exercise_bounded_custody({}, error="Exact Radio enrollment required", measure=True)

    def test_measure_refuses_drifted_protected_receipt(self):
        self.exercise_bounded_custody({"source":SECOND_SOURCE,"tree":"f"*40},
                                      error="verified custody receipt differs", measure=True, drift=True)

    def exercise_bounded_custody(self, exact_fields, *, error=None, measure=False, drift=False, tooling=False):
        old=self.first()
        new=self.admit(True)
        custody,policy=self.make_verified_custody(new)
        legacy=json.loads(policy.read_bytes())
        pin=legacy["pending"]["radio"]
        legacy["pending"]={}
        policy.write_bytes(adapter.json_bytes(legacy))
        companion=policy.with_name("l3-discovery-window.json")
        comp={"kind":"rcat.stage.l3.bounded-pilot.v1",
              "intake_policy_digest":"sha256:"+hashlib.sha256(policy.read_bytes()).hexdigest(),
              "issued_at":legacy["issued_at"],"expires_at":legacy["expires_at"],
              "pending":{"radio":{"baseline":old["source_sha"],"bridge":old["source_sha"],**exact_fields}}}
        companion.write_bytes(adapter.json_bytes(comp))
        companion.chmod(0o600)
        authority="sha256:"+hashlib.sha256(companion.read_bytes()).hexdigest()
        prefix="radio-bounded-"+old["source_sha"]
        def write_custody(name,value):
            path=custody.parent/name
            path.write_bytes(adapter.json_bytes(value))
            path.chmod(0o600)
        native_auth={"kind":"rcat.radio.stage.bounded-activation.v1",
              "machine_id":MACHINE,"request_id":"3"*32,"authority_digest":authority,
              "baseline":old["source_sha"],"expected_current":old["archive_sha256"],
              "expected_previous":None,"expected_journal_request_id":self.a.journal()["request_id"],
              "issued_at":legacy["issued_at"],"expires_at":legacy["expires_at"]}
        self.put("bounded-activation.json",adapter.json_bytes(native_auth))
        original=(self.root/"transaction.json").read_bytes()
        with patch.object(adapter,"BOUNDED_BASE",old["source_sha"]), \
             patch.object(adapter,"BOUNDED_ARCHIVE",old["archive_sha256"]):
            marker=self.root/("bounded-activation-"+old["source_sha"]+".json")
            def run():
                if not measure:
                    return self.poll_custody()
                with self.a.lock(), patch.object(self.a,"apply",side_effect=AssertionError("apply")), \
                     patch.object(adapter,"write_new",side_effect=AssertionError("write")), \
                     patch.object(self.runtime,"inspect",side_effect=AssertionError("inspect")), \
                     patch.object(self.runtime,"start",side_effect=AssertionError("start")):
                    return self.a.measure_bounded_candidate()
            if error is None:
                self.assertEqual(run()["status"],"waiting_verified_custody")
            self.assertFalse(marker.exists())
            write_custody(prefix+".attempt",{"authority_digest":authority,"source":new["source_sha"]})
            write_custody(prefix+".resolved.json",{"kind":"rcat.stage.l3.bounded-custody.v1",
                        "authority_digest":authority,"pins":pin,"deployment_executed":False})
            receipt_path=custody/"receipt.json"
            receipt=json.loads(receipt_path.read_bytes())
            if drift:
                receipt["run_id"] += 1
            # Digest the protected file bytes, not a normalized copy.
            receipt_path.write_bytes(json.dumps(receipt,indent=2).encode())
            if error is not None:
                starts,checks=self.runtime.starts,list(self.runtime.checks)
                with self.assertRaisesRegex(adapter.Refused,error):
                    run()
                self.assertFalse(marker.exists())
                self.assertEqual(self.a.pointer("current"),old["archive_sha256"])
                self.assertEqual(self.a.journal()["request_id"],f'{1:032x}')
                self.assertEqual((self.runtime.starts,self.runtime.checks),(starts,checks))
                return
            if measure:
                before={p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*")
                        if p.is_file() and not p.is_symlink()}
                self.assertEqual(run(),{"status":"ready","operation":"measure-bounded-candidate",
                    "source":new["source_sha"],"bridge":old["source_sha"],
                    "source_tree":exact_fields["tree"],"runtime_base":old["source_sha"],
                    "evidence_digest":"sha256:"+hashlib.sha256(receipt_path.read_bytes()).hexdigest()})
                self.assertEqual(before,{p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*")
                                        if p.is_file() and not p.is_symlink()})
                self.assertFalse(marker.exists())
                self.assertFalse((self.root/"inbox"/(new["archive_sha256"]+".tar.gz")).exists())
                self.assertEqual(self.a.pointer("current"),old["archive_sha256"])
                return
            # The ordinary existing cron call now uses the protected
            # enrollment and verified custody, not a per-release manual plan.
            result=self.poll_custody()
            self.assertEqual(result["archive_sha256"],new["archive_sha256"])
            self.assertEqual(self.verify()["source_sha"],new["source_sha"])
            self.assertEqual(self.poll_custody()["status"],"no_pending_activation")
            self.assertEqual((self.root/"transaction.json").read_bytes(),original)
            self.assertEqual(self.a.journal()["request_id"],"3"*32)
            self.assertEqual(self.runtime.starts,1)
            # A successor must follow this exact, independently healthy transaction.
            tip=self.a.state()
            sources,original_id=self.a.accepted_chain(*tip)
            self.assertEqual(sources,{old["source_sha"],new["source_sha"]})
            self.assertEqual(original_id,f"{1:032x}")
            self.runtime.healthy=False
            with self.assertRaises(adapter.Refused):
                self.a.accepted_chain(*tip)
            self.runtime.healthy=True
            self.put("bounded-activation.json",adapter.json_bytes(dict(native_auth,
                kind="rcat.radio.stage.bounded-activation.v2",request_id="4"*32,
                baseline=new["source_sha"],expected_current=new["archive_sha256"],
                expected_previous=old["archive_sha256"],expected_journal_request_id="3"*32)))
            with self.assertRaisesRegex(adapter.Refused,"intake enrollment differs"):
                self.poll_custody()
            # A new signed custody fixture for the next direct source exercises
            # the actual native entrypoint and its per-predecessor reservation.
            third="7"*40
            with patch.dict(globals(),{"SECOND_SOURCE":third}):
                later=self.admit(True)
            _,policy=self.make_verified_custody(later)
            new_pin=json.loads(policy.read_bytes())["pending"]["radio"]
            policy.write_bytes(adapter.json_bytes(legacy))
            comp["pending"]["radio"]=dict(baseline=new["source_sha"],bridge=new["source_sha"],
                                          source=third,tree="b"*40)
            if tooling:
                comp["pending"]["radio"].update(
                    bridge="8"*40, bridge_tree="9"*40,
                    release_scope=tooling if isinstance(tooling,str) else "reviewed-product-v1")
            companion.write_bytes(adapter.json_bytes(comp))
            authority="sha256:"+hashlib.sha256(companion.read_bytes()).hexdigest()
            prefix="radio-bounded-"+new["source_sha"]
            write_custody(prefix+".attempt",dict(authority_digest=authority,source=third))
            write_custody(prefix+".resolved.json",dict(kind="rcat.stage.l3.bounded-custody.v1",
                          authority_digest=authority,pins=new_pin,deployment_executed=False))
            next_auth=json.loads((self.root/"bounded-activation.json").read_bytes())
            self.put("bounded-activation.json",adapter.json_bytes(dict(next_auth,authority_digest=authority)))
            if tooling:
                # Only a protected companion using a recognized explicit scope may activate.
                valid=comp["pending"]["radio"]["release_scope"]
                comp["pending"]["radio"]["release_scope"]="unknown-component-scope"
                companion.write_bytes(adapter.json_bytes(comp))
                invalid_authority="sha256:"+hashlib.sha256(companion.read_bytes()).hexdigest()
                self.put("bounded-activation.json",adapter.json_bytes(dict(next_auth,authority_digest=invalid_authority)))
                with self.assertRaisesRegex(adapter.Refused,"intake enrollment differs"):
                    self.poll_custody()
                self.assertEqual(self.a.pointer("current"),new["archive_sha256"])
                comp["pending"]["radio"]["release_scope"]=valid
                companion.write_bytes(adapter.json_bytes(comp))
                self.put("bounded-activation.json",adapter.json_bytes(dict(next_auth,authority_digest=authority)))
            self.assertEqual(self.poll_custody()["source_sha"],third)
            self.assertEqual(self.poll_custody()["status"],"no_pending_activation")
            self.assertEqual(self.a.accepted_chain(*self.a.state())[0],sources|{third})
            self.assertEqual((self.root/"transaction.json").read_bytes(),original)
            saved=json.loads(marker.read_bytes())
            saved["transaction"]["source_sha"]="e"*40
            self.put(marker.name,adapter.json_bytes(saved))
            with self.assertRaises(adapter.Refused):
                self.a.accepted_chain(*tip)
            # A replaced enrollment cannot reset the fixed single-use marker.
            self.put("bounded-activation.json",adapter.json_bytes(dict(native_auth,request_id="4"*32)))
            with self.assertRaises(adapter.Refused):
                self.poll_custody()

    def test_verified_custody_bridge_activates_only_authorized_release(self):
        old = self.first()
        new = self.admit(True)
        self.make_verified_custody(new)
        # Existing manual approval remains unrelated to new custody.
        self.put('approval.json', adapter.json_bytes(old))
        self.assertEqual(self.poll_custody()['status'], 'no_pending_activation')
        q = self.auth(new, 2, current=old['archive_sha256'])
        result = self.poll_custody()
        self.assertEqual(result['archive_sha256'], new['archive_sha256'])
        self.assertEqual(self.runtime.starts, 1)
        self.assertEqual(self.a.read_json(self.root / 'approval.json'), old)
        self.assertEqual(self.a.read_json(self.root / 'receipts' / (new['archive_sha256']+'.json'))['verification'],
                         adapter.CUSTODY_VERIFICATION)
        self.assertEqual(self.verify()['source_sha'], new['source_sha'])
        self.assertTrue((self.root / 'transactions' / q['request_id']).exists())
        self.assertEqual(self.poll_custody()['status'], 'no_pending_activation')

    def test_verified_custody_bridge_refuses_tamper_and_expired_transaction(self):
        old = self.first()
        new = self.admit(True)
        custody, _ = self.make_verified_custody(new)
        q = self.auth(new, 2, current=old['archive_sha256'], not_after=self.now-1)
        self.assertEqual(self.poll_custody()['status'], 'expired_activation')
        q = self.auth(new, 3, current=old['archive_sha256'])
        (custody / 'bundle.jsonl').write_bytes(b'changed')
        with self.assertRaisesRegex(adapter.Refused, 'custody receipt differs'):
            self.poll_custody()
        self.assertFalse((self.root / 'transactions' / q['request_id']).exists())
        self.assertEqual(self.a.pointer('current'), old['archive_sha256'])

    def test_verified_custody_bridge_waits_without_consuming_request(self):
        old = self.first()
        new = self.admit(True)
        custody, _ = self.make_verified_custody(new)
        custody.rename(custody.with_name('not-yet-present'))
        q = self.auth(new, 2, current=old['archive_sha256'])
        self.assertEqual(self.poll_custody()['status'], 'waiting_verified_custody')
        self.assertFalse((self.root / 'transactions' / q['request_id']).exists())
        self.assertEqual(self.a.pointer('current'), old['archive_sha256'])

    def test_poll_only_existing_authorized_activation(self):
        self.assertEqual(self.poll()['status'], 'no_pending_activation')
        old = self.admit()
        self.auth(old, 1)
        self.assertEqual(self.poll()['status'], 'healthy')
        self.assertEqual(self.poll()['status'], 'no_pending_activation')
        new = self.admit(True)
        self.auth(new, 2, current=old['archive_sha256'])
        self.assertEqual(self.poll()['archive_sha256'], new['archive_sha256'])
        self.assertEqual(self.poll()['status'], 'no_pending_activation')
        self.assertEqual(self.runtime.starts, 1)

    def test_poll_never_executes_expired_or_rollback_transaction(self):
        old = self.first()
        new = self.admit(True)
        self.auth(new, 2, current=old['archive_sha256'], not_after=self.now-1)
        self.assertEqual(self.poll()['status'], 'expired_activation')
        self.auth(old, 3, 'rollback', old['archive_sha256'])
        self.assertEqual(self.poll()['status'], 'manual_rollback_pending')
        self.assertEqual(self.a.pointer('current'), old['archive_sha256'])
        self.assertFalse((self.root / 'transactions' / f'{3:032x}').exists())

    def test_poll_refuses_consumed_request_change(self):
        old = self.first()
        self.auth(old, 1, current=old['archive_sha256'])
        with self.assertRaises(adapter.Refused):
            self.poll()

    def test_initial_activation_and_replay(self):
        r = self.admit()
        q = self.auth(r, 1)
        self.preflight()
        self.assertFalse((self.root / 'journal.json').exists())
        self.assertFalse((self.root / 'transactions' / q['request_id']).exists())
        result = self.run_action('activate')
        self.assertEqual(result['archive_sha256'], r['archive_sha256'])
        self.assertEqual(self.runtime.starts, 1)
        self.assertEqual(self.verify()['status'], 'healthy')
        self.assertEqual((self.root / 'current').readlink().as_posix(), 'releases/' + r['archive_sha256'])
        self.assertTrue((self.root / 'transactions' / q['request_id']).is_file())
        self.auth(r, 1, current=r['archive_sha256'])
        with self.assertRaises(adapter.Refused):
            self.run_action('activate')

    def test_second_release_and_explicit_rollback(self):
        old = self.first()
        new = self.admit(True)
        self.auth(new, 2, current=old['archive_sha256'])
        self.run_action('activate')
        self.assertEqual(self.runtime.starts, 1)  # atomic pointer, no service restart
        self.assertEqual(self.verify()['previous_archive_sha256'], old['archive_sha256'])
        self.auth(old, 3, 'rollback', new['archive_sha256'])
        self.assertEqual(self.run_action('rollback')['archive_sha256'], old['archive_sha256'])
        self.assertEqual(self.verify()['source_sha'], old['source_sha'])

    def test_failure_blocks_new_activation_and_explicit_recovery(self):
        old = self.first()
        new = self.admit(True)
        self.auth(new, 2, current=old['archive_sha256'])
        # Baseline is healthy; fail only when adapter has attempted the new health.
        original = self.runtime.health
        def health(manifest):
            if manifest.get('assets/index.js') == (len(b'const offline = 2;'), hashlib.sha256(b'const offline = 2;').hexdigest()):
                raise adapter.Refused('new release unhealthy')
            original(manifest)
        self.runtime.health = health
        with self.assertRaises(adapter.Refused):
            self.run_action('activate')
        self.assertEqual(self.a.journal()['status'], 'failed')
        self.assertEqual(self.a.pointer('current'), new['archive_sha256'])
        self.auth(new, 3, current=new['archive_sha256'])
        with self.assertRaises(adapter.Refused):
            self.run_action('activate')
        self.auth(old, 4, 'rollback', new['archive_sha256'])
        self.assertEqual(self.run_action('rollback')['archive_sha256'], old['archive_sha256'])
        self.assertEqual(self.verify()['status'], 'healthy')

    def test_first_failure_has_no_invented_rollback(self):
        r = self.admit()
        self.auth(r, 1)
        self.runtime.healthy = False
        with self.assertRaises(adapter.Refused):
            self.run_action('activate')
        self.auth(r, 2, 'rollback', r['archive_sha256'])
        with self.assertRaises(adapter.Refused):
            self.run_action('rollback')
        self.assertEqual(self.a.journal()['status'], 'failed')

    def test_reject_expiry_wrong_target_wrong_baseline(self):
        r = self.admit()
        for i, bad in enumerate([{'not_after': self.now - 1}, {'machine_id': 'b'*32},
                                 {'source_sha': '3'*40}, {'expected_current': '0'*64}], 1):
            self.auth(r, i, **bad)
            with self.assertRaises((adapter.Refused, ValueError)):
                self.run_action('activate')
        self.assertFalse((self.root / 'journal.json').exists())

    def test_archive_changed_after_receipt_and_foreign_port(self):
        r = self.admit()
        self.auth(r, 1)
        self.runtime.occupied = True
        with self.assertRaises(adapter.Refused):
            self.run_action('activate')
        self.runtime.occupied = False
        self.put('inbox/' + r['archive_sha256'] + '.tar.gz', b'tamper')
        with self.assertRaises(ValueError):
            self.run_action('activate')
        self.assertFalse((self.root / 'journal.json').exists())

    def test_unsafe_pointer_and_drifted_file_refused(self):
        r = self.first()
        p = self.root / 'releases' / r['archive_sha256'] / 'index.html'
        p.write_bytes(b'changed')
        with self.assertRaises(adapter.Refused):
            self.verify()
        (self.root / 'current').unlink()
        (self.root / 'current').symlink_to('/etc')
        with self.assertRaises(adapter.Refused):
            self.verify()

    def test_pending_journal_requires_exact_recovery(self):
        old = self.first()
        new = self.admit(True)
        self.auth(new, 2, current=old['archive_sha256'])
        # Simulate a failure AFTER consume/journal but before mutating pointers.
        original = self.a.prepare
        def fail(*arguments):
            raise adapter.Refused('pre-switch exception')
        self.a.prepare = fail
        with self.assertRaises(adapter.Refused):
            self.run_action('activate')
        self.a.prepare = original
        self.assertEqual(self.a.pointer('current'), old['archive_sha256'])
        self.auth(new, 3, current=old['archive_sha256'])
        with self.assertRaises(adapter.Refused):
            self.run_action('activate')
        self.auth(old, 4, 'rollback', old['archive_sha256'])
        self.assertEqual(self.run_action('rollback')['archive_sha256'], old['archive_sha256'])
        self.assertEqual(self.verify()['status'], 'healthy')

    def test_protected_files_and_lock_refuse_bad_modes(self):
        r = self.admit()
        self.auth(r, 1)
        (self.root / 'approval.json').chmod(0o644)
        with self.assertRaises(adapter.Refused):
            self.preflight()
        (self.root / 'approval.json').chmod(0o600)
        (self.root / 'lock').chmod(0o644)
        with self.assertRaises(adapter.Refused):
            self.preflight()

    def test_stale_generation_and_previous_pointer_binding(self):
        old = self.first()
        new = self.admit(True)
        self.auth(new, 2, current=old['archive_sha256'], expected_journal_request_id=None)
        with self.assertRaises(adapter.Refused):
            self.run_action('activate')
        self.auth(new, 3, current=old['archive_sha256'], expected_previous='4'*64)
        with self.assertRaises(adapter.Refused):
            self.run_action('activate')

    def test_journal_consumed_binding_and_symlink_refusal(self):
        self.first()
        marker = self.root / 'transactions' / f'{1:032x}'
        record = json.loads(marker.read_text())
        self.put('transactions/' + f'{1:032x}', adapter.json_bytes(dict(record, machine_id='b'*32)))
        with self.assertRaises(adapter.Refused):
            self.verify()
        marker.unlink()
        marker.symlink_to(self.root / 'transaction.json')
        with self.assertRaises(OSError):
            self.verify()

    def test_cli_refuses_untrusted_sibling_before_import(self):
        # Even if running tests as root, /tmp or equivalent nonprotected source
        # path must be refused before the sibling fixture is executed.
        script = self.root / 'rrn-stage-listener-adapter.py'
        script.write_bytes(Path(adapter.__file__).read_bytes())
        marker = self.root / 'imported'
        (self.root / 'rrn-stage-listener-admission.py').write_text(
            'from pathlib import Path\nPath(' + repr(str(marker)) + ').touch()\n')
        for flags in ([], ['-I', '-B']):
            done = subprocess.run([sys.executable, *flags, str(script), '--preflight'],
                                  capture_output=True, text=True)
            self.assertNotEqual(done.returncode, 0)
            self.assertFalse(marker.exists())

    def test_admission_loader_ignores_forged_cached_bytecode(self):
        source = (Path(adapter.__file__).parent / 'rrn-stage-listener-admission.py').read_bytes()
        p = self.root / 'rrn-stage-listener-admission.py'
        marker = self.root / 'cached-imported'
        fixture = ('from pathlib import Path\nPath(' + repr(str(marker)) + ').touch()\n').encode()
        p.write_bytes(fixture + b'#' + b' ' * (len(source) - len(fixture) - 1))
        timestamp = 1000000000
        os.utime(p, (timestamp, timestamp))
        py_compile.compile(str(p), doraise=True, invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
        p.write_bytes(source)
        os.utime(p, (timestamp, timestamp))
        original = adapter.admission
        try:
            with patch.object(adapter, 'HERE', self.root):
                adapter.load_admission()
            self.assertEqual(adapter.admission.COMPONENT, adapter.COMPONENT)
            self.assertFalse(marker.exists())
        finally:
            adapter.admission = original

    def test_unit_identity_refuses_loaded_execstart_or_dropin_drift(self):
        fields = {'FragmentPath': str(adapter.UNIT_PATH), 'DropInPaths': '',
                  'NeedDaemonReload': 'no', 'LoadState': 'loaded', 'UnitFileState': 'static',
                  'ActiveState': 'inactive', 'MainPID': '0',
                  'ExecStart': '{ path=/usr/bin/python3 ; argv[]=' + adapter.EXPECTED_ARGV +
                               ' ; ignore_errors=no ; start_time=[n/a] ; }'}
        self.assertEqual(adapter.validate_unit_fields(fields), (False, 0))
        for bad in ({'DropInPaths': '/etc/override.conf'}, {'NeedDaemonReload': 'yes'},
                    {'ExecStart': fields['ExecStart'].replace('127.0.0.1','0.0.0.0')}):
            with self.assertRaises(adapter.Refused):
                adapter.validate_unit_fields(dict(fields, **bad))

    def test_read_only_readiness_wait_not_restart(self):
        r = adapter.LocalRuntime()
        with patch.object(r, 'inspect', side_effect=[False, adapter.NotReady('starting'), True]), \
                patch.object(r, 'command') as command, patch.object(adapter.time, 'sleep'):
            r.start()
        command.assert_called_once_with('start', adapter.UNIT)

    def test_health_checks_actual_fixed_loopback_bytes_and_root_index(self):
        runtime = adapter.LocalRuntime()
        content = b'expected compiled index'
        manifest = {'index.html': (len(content), hashlib.sha256(content).hexdigest())}
        class Response(io.BytesIO):
            status = 200
        with patch.object(runtime, 'inspect', return_value=True), \
                patch.object(adapter.urllib.request, 'build_opener') as build:
            open_mock = build.return_value.open
            open_mock.side_effect = [Response(content), Response(content)]
            runtime.health(manifest)
            self.assertEqual([c.args[0] for c in open_mock.call_args_list],
                             ['http://127.0.0.1:18600/index.html', 'http://127.0.0.1:18600/'])
            proxy, redirect = build.call_args.args
            self.assertEqual(proxy.proxies, {})
            self.assertIsInstance(redirect, adapter.NoRedirect)
            open_mock.side_effect = [Response(b'wrong')]
            with self.assertRaises(adapter.Refused):
                runtime.health(manifest)

    def test_locked_txn_refuses_concurrent_lock(self):
        with self.a.lock():
            with self.assertRaises(BlockingIOError):
                with self.a.lock():
                    self.fail('unexpected second lock')

    def test_port_parser_detects_ipv4_and_ipv6_conflicts(self):
        lines = 'header\n 0: 0100007F:48A8 00000000:0000 0A 0:0 0:0 0 0 0 42\n'
        ipv6 = 'header\n 0: 00000000000000000000000000000000:48A8 00000000:0000 0A 0:0 0:0 0 0 0 43\n'
        self.assertEqual(adapter.port_entries(lines, ipv6), [(4, '0100007F', '42'), (6, '00000000000000000000000000000000', '43')])


if __name__ == '__main__':
    unittest.main()
