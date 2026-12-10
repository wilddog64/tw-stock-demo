"""Behavioral contract tests using an ssh-like remote-shell harness."""
import json
import os
import pathlib
import re
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "deploy/demo-host/install-remote.sh"
REF = "0123456789abcdef0123456789abcdef01234567"
OTHER = "1123456789abcdef0123456789abcdef01234567"
NEWEST = "stockdemo-20261209T120000Z.dump"


def run(args, **kw):
    return subprocess.run(args, text=True, capture_output=True, check=False, **kw)


class Rig:
    def __init__(self, path, bash="/bin/bash"):
        self.root = pathlib.Path(path)
        self.home = self.root / "home"
        self.home.mkdir(parents=True)
        self.local_home = self.root / "local-home"
        self.local_home.mkdir()
        assert self.local_home != self.home
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.origin = self.root / "origin.git"
        seed = self.root / "seed"
        seed.mkdir()
        run(["git", "init", "-q", str(seed)])
        (seed / "deploy/demo-host").mkdir(parents=True)
        (seed / "deploy/demo-host/bootstrap.sh").write_text("placeholder\n")
        (seed / "deploy/demo-host/deploy.sh").write_text("placeholder\n")
        (seed / "payload").write_text("first\n")
        run(["git", "-C", str(seed), "add", "."])
        run(["git", "-C", str(seed), "-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-qm", "first"])
        self.old = run(["git", "-C", str(seed), "rev-parse", "HEAD"]).stdout.strip()
        (seed / "payload").write_text("second\n")
        run(["git", "-C", str(seed), "add", "."])
        run(["git", "-C", str(seed), "-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-qm", "second"])
        self.head = run(["git", "-C", str(seed), "rev-parse", "HEAD"]).stdout.strip()
        run(["git", "clone", "-q", "--bare", str(seed), str(self.origin)])
        self.assert_target()
        self.sshlog = self.root / "ssh.jsonl"
        self.sudolog = self.root / "sudo.jsonl"
        self.bashlog = self.root / "bash.jsonl"
        self.nclog = self.root / "nc.jsonl"
        self.gitlog = self.root / "git.jsonl"
        self.envlog = self.root / "bash-env.jsonl"
        self.actions = self.root / "actions.json"
        self.actions.write_text("{}")
        self._stubs()

    def assert_target(self):
        assert self.home.is_dir() and self.origin.is_dir() and (self.origin / "HEAD").exists()

    def write(self, name, body):
        p = self.bin / name
        p.write_text(body.replace("\n+", "\n"))
        p.chmod(0o755)

    def _stubs(self):
        self.write("ssh", r'''#!/usr/bin/env python3
import json, os, pathlib, subprocess, sys
a=sys.argv[1:]; tty=False; i=0
while i<len(a):
 if a[i]=='-t': tty=True; i+=1
 elif a[i]=='-o': i+=2
 elif a[i]=='--': i+=1; break
 elif a[i].startswith('-'): i+=1
 else: break
if i>=len(a): sys.exit(2)
host=a[i]; cmd=' '.join(a[i+1:])
with open(os.environ['SSH_LOG'],'a') as f:f.write(json.dumps({'argv':a,'host':host,'tty':tty,'command':cmd})+'\n')
n=sum(1 for _ in open(os.environ['SSH_LOG']))
if os.environ.get('SSH_FAIL_CALL')==str(n):sys.exit(int(os.environ.get('SSH_FAIL_RC','255')))
env=os.environ.copy(); env['HOME']=os.environ['SCRATCH_HOME']; env['PATH']=os.environ['REMOTE_PATH']
env.pop('KUBECONFIG',None)
p=subprocess.run(['/bin/sh','-c',cmd],input=sys.stdin.buffer.read(),env=env,cwd=env['HOME'])
action=json.load(open(os.environ['ACTIONS'])).get(str(n)); checkout=pathlib.Path(env['HOME'])/os.environ.get('DEMO_HOST_DIR','tw-stock-demo')
if action=='dirty':
 with open(checkout/'deploy/demo-host/bootstrap.sh','a') as f:f.write('dirty\n')
elif action=='move_head':subprocess.run(['git','-C',str(checkout),'checkout','--detach',os.environ['OTHER_REF']],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
sys.exit(p.returncode)
''')
        self.write("sudo", r'''#!/usr/bin/env python3
import json, os, subprocess, sys
with open(os.environ['SUDO_LOG'],'a') as f:f.write(json.dumps(sys.argv[1:])+'\n')
sys.exit(subprocess.call(sys.argv[1:],env=os.environ.copy()))
''')
        real_git = shutil.which("git")
        git_stub = "#!/usr/bin/env python3\nimport json,os,sys,subprocess\na=sys.argv[1:]\nwith open(os.environ['GIT_LOG'],'a') as f:f.write(json.dumps(a)+'\\n')\nsys.exit(subprocess.call([" + repr(real_git) + "]+a))\n"
        self.write("git", git_stub)
        self.write("bash", r'''#!/usr/bin/env python3
import json, os, sys
a=sys.argv[1:]; path=a[0] if a else ''
if path in ('deploy/demo-host/bootstrap.sh','deploy/demo-host/deploy.sh'):
 with open(os.environ['BASH_LOG'],'a') as f:f.write(json.dumps(a)+'\n')
 with open(os.environ['BASH_ENV_LOG'],'a') as f:f.write(json.dumps({'argv':a,'confirm':os.environ.get('DEMO_HOST_CONFIRM_RESTORE'),**({'kubeconfig':os.environ.get('KUBECONFIG')} if path.endswith('deploy.sh') else {})})+'\n')
 verb=a[1] if len(a)>1 else ''
 if path.endswith('bootstrap.sh'):
  if os.environ.get('BOOTSTRAP_FAIL')==verb:sys.exit(23)
  print('PASS: '+verb)
 else:
  # stub from real capture: demo host, deployer, 2026-12-10 (P1)
  if os.environ.get('KUBECONFIG')!=os.path.join(os.environ['HOME'],'.kube/config'):
   print('error: error loading config file "/etc/rancher/k3s/k3s.yaml": open /etc/rancher/k3s/k3s.yaml: permission denied',file=sys.stderr); sys.exit(25)
  if os.environ.get('DEPLOY_FAIL')==verb:sys.exit(24)
  if verb=='status':print('current: '+os.environ.get('STATUS_CURRENT',os.environ['EXPECTED_REF'])+'\nprevious: \nhistory:\n2026-12-09T00:00:00Z '+(os.environ['EXPECTED_REF'] if 'STATUS_CURRENT' in os.environ else os.environ['OTHER_REF'])+' deploy')
  elif verb=='backups':
   if os.environ.get('NO_DUMPS')=='1':print('noise only')
   else:print('error /backups/stockdemo-20261209T130000Z.dump.partial-x\n8.0K\t/backups/'+os.environ.get('NEWEST_DUMP','stockdemo-20261209T120000Z.dump')+'\n7.0K\t/backups/stockdemo-20261209T110000Z.dump')
  else:print('OK '+verb)
 sys.exit(0)
os.execv('/bin/bash',['/bin/bash']+a)
''')
        self.write("dscacheutil", "#!/usr/bin/env python3\nimport sys\naddr='.'.join(('192','0','2','2'))\nsys.exit(1) if any('unresolvable' in x for x in sys.argv) else print('ip_address: '+addr)\n")
        self.write("nc", r'''#!/usr/bin/env python3
import json, os, sys
a=sys.argv[1:]
with open(os.environ['NC_LOG'],'a') as f:f.write(json.dumps(a)+'\n')
if a[-2]==os.environ['CONTROL_ADDR']:sys.exit(1 if os.environ.get('NC_CONTROL_FAIL')=='1' else 0)
if a[-2]==os.environ.get('PUBLIC_ADDR') and a[-1]==os.environ.get('NC_OPEN_PORT'):sys.exit(0)
sys.exit(1)
''')

    def env(self, **extra):
        env = os.environ.copy()
        for k in ("KUBECONFIG", "PUBLIC_ADDR", "PROBE_CONTROL_ADDR", "DEMO_HOST_CONFIRM_RESTORE", "SSH_FAIL_CALL", "SSH_FAIL_RC", "BOOTSTRAP_FAIL", "DEPLOY_FAIL", "STATUS_CURRENT", "NO_DUMPS", "NC_OPEN_PORT", "NC_CONTROL_FAIL"):
            env.pop(k, None)
        env.update({"PATH": str(self.bin)+os.pathsep+os.environ["PATH"], "HOME": str(self.local_home), "SCRATCH_HOME": str(self.home),
                    "REMOTE_PATH": str(self.bin)+os.pathsep+os.environ["PATH"], "SSH_LOG": str(self.sshlog), "SUDO_LOG": str(self.sudolog),
                    "BASH_LOG": str(self.bashlog), "BASH_ENV_LOG": str(self.envlog), "GIT_LOG": str(self.gitlog), "NC_LOG": str(self.nclog), "ACTIONS": str(self.actions),
                    "DEMO_HOST_REPO_URL": str(self.origin), "DEMO_HOST_DIR": "tw-stock-demo", "EXPECTED_REF": self.head,
                    "OTHER_REF": self.old, "CONTROL_ADDR": "control.example", "DEMO_HOST_ASSUME_TTY": "1", "NC_BIN": str(self.bin/"nc")})
        env.update(extra)
        assert "KUBECONFIG" not in env or "KUBECONFIG" in extra
        return env

    def invoke(self, *flags, bash="/bin/bash", script=SCRIPT, ref=None, **env):
        self.assert_target()
        target = ref or self.head
        env.setdefault("EXPECTED_REF", target)
        return subprocess.run([bash, str(script), "host", target, *flags], cwd=ROOT, env=self.env(**env), input="", text=True, capture_output=True)

    def read(self, path):
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def calls(self): return self.read(self.sshlog)
    def sudo(self): return self.read(self.sudolog)
    def bash_calls(self): return self.read(self.bashlog)
    def git_calls(self): return self.read(self.gitlog)
    def checkout(self): return self.home / "tw-stock-demo"


def rig(path):
    result = Rig(path)
    assert result.home.exists() and result.origin.exists() and next(result.bin.iterdir()).parent == result.bin
    return result


def case1(path, bash="/bin/bash"):
    bad = [
        (("user@h", REF), {}), (("-oProxyCommand=x", REF), {}), (("h h", REF), {}),
        (("h", "a"*39), {}), (("h", "A"*40), {}), (("h", REF), {"DEMO_HOST_DIR":"-"}),
        (("h", REF), {"DEMO_HOST_DIR":"--bare"}), (("h", REF), {"DEMO_HOST_DIR":"."}),
        (("h", REF), {"DEMO_HOST_DIR":"a/../b"}), (("h", REF), {"DEMO_HOST_DIR":"/tmp/x"}),
        (("h", REF), {"DEMO_HOST_REPO_URL":"-u"}), (("h", REF), {"DEMO_HOST_REPO_URL":"http://x"}),
        (("h", REF), {"DEMO_HOST_REPO_URL":"https://a b"}), (("h", REF), {"DEMO_HOST_REPO_URL":"https://x;id"}),
        (("h", REF), {"PUBLIC_ADDR":"-v","PROBE_CONTROL_ADDR":"control.example"}),
        (("h", REF), {"PUBLIC_ADDR":"a;b","PROBE_CONTROL_ADDR":"control.example"}), (("h", REF,"--unknown"), {})]
    for i,(args,extra) in enumerate(bad):
        x=rig(path/str(i)); r=subprocess.run([bash,str(SCRIPT),*args],cwd=ROOT,env=x.env(**extra),input="",text=True,capture_output=True)
        assert r.returncode==2 and x.calls()==[],(args,r.stdout,r.stderr)
    x=rig(path/"valid"); r=x.invoke("--skip-install",bash=bash)
    assert r.returncode==0 and "checkout: PASS" in r.stdout and len(x.calls())==4


def case2(path,bash="/bin/bash"):
    x=rig(path); r=x.invoke("--skip-install",bash=bash,ref=x.old)
    assert r.returncode==0 and run(["git","-C",str(x.checkout()),"rev-parse","HEAD"]).stdout.strip()==x.old
    assert any(c[-3:]==["checkout","--detach",x.old] for c in x.git_calls())


def case3(path,bash="/bin/bash"):
    for kind in ("dirty","foreign","symlink","nested"):
        x=rig(path/kind); d=x.checkout()
        if kind=="symlink":d.symlink_to(x.origin)
        elif kind=="nested":
            run(["git","clone","-q",str(x.origin),str(d.parent)]); d.mkdir()
        else:
            run(["git","clone","-q",str(x.origin),str(d)])
            if kind=="dirty":(d/"untracked").write_text("dirty")
            else:run(["git","-C",str(d),"remote","set-url","origin",str(x.root/"foreign.git")])
        r=x.invoke("--skip-install",bash=bash)
        assert r.returncode!=0 and "checkout: FAIL" in r.stdout and "deploy: NOT RUN" in r.stdout
        if kind=="dirty": assert "refusing dirty checkout" in r.stderr
        if kind=="nested": assert "refusing nested checkout" in r.stderr
    x=rig(path/"clean"); run(["git","clone","-q",str(x.origin),str(x.checkout())]); r=x.invoke("--skip-install",bash=bash)
    assert r.returncode==0


def case4(path,bash="/bin/bash"):
    x=rig(path); unknown="f"*40; r=x.invoke("--skip-install",bash=bash,ref=unknown)
    assert r.returncode!=0 and "checkout: FAIL" in r.stdout and "deploy: NOT RUN" in r.stdout
    calls=x.git_calls(); cat=next(i for i,c in enumerate(calls) if "cat-file" in c)
    assert not any("checkout" in c for c in calls[:cat])


def case5(path,bash="/bin/bash"):
    for action in ("dirty","move_head"):
        x=rig(path/action); x.actions.write_text(json.dumps({"1":action})); r=x.invoke(bash=bash)
        assert r.returncode!=0 and x.sudo()==[] and "install: FAIL" in r.stdout
    x=rig(path/"control"); r=x.invoke(bash=bash)
    assert r.returncode==0 and x.sudo()==[["bash","deploy/demo-host/bootstrap.sh","install"],["bash","deploy/demo-host/bootstrap.sh","check"]]
    install=next(c for c in x.calls() if c["tty"]); assert "-t" in install["argv"] and "-tt" not in install["argv"]


def password_bypass_present(source):
    return any(value in source for value in ("sudo -S", "SUDO_ASKPASS", "NOPASSWD", "sshpass", "StrictHostKeyChecking=no", "-tt"))


def case6(path,bash="/bin/bash"):
    x=rig(path); r=x.invoke(bash=bash); assert r.returncode==0
    trace=json.dumps(x.calls()+x.sudo()).lower().replace(str(x.root).lower(),"")
    assert not any(v in trace for v in ("-S","-A","ASKPASS","NOPASSWD","sshpass","password","-tt"))
    src=SCRIPT.read_text()
    assert not password_bypass_present(src)
    line=next(v for v in src.splitlines() if v.lstrip().startswith("if ssh -t"))
    assert "|" not in line and "$(`" not in line and "$(" not in line
    copy=path/"planted.sh"; copy.write_text(src+"\nsudo -S true\n"); assert password_bypass_present(copy.read_text())


def case7(path,bash="/bin/bash"):
    cases=[({"ref":"f"*40},(),"checkout","deploy"),({"BOOTSTRAP_FAIL":"install"},(),"install","check"),
           ({"BOOTSTRAP_FAIL":"check"},(),"install","deploy"),({"DEPLOY_FAIL":"deploy"},("--drills",),"deploy","backup-now"),
           ({"DEPLOY_FAIL":"backup-now"},("--drills",),"drills","restore"),({"SSH_FAIL_CALL":"1","SSH_FAIL_RC":"255"},(),"checkout-ssh","deploy")]
    for i,(env,flags,row,absent) in enumerate(cases):
        x=rig(path/str(i)); r=x.invoke(*flags,bash=bash,**env); expected="checkout: FAIL (ssh)" if row=="checkout-ssh" else f"{row}: FAIL"
        assert r.returncode!=0 and expected in r.stdout
        assert not any(call[-1] == absent for call in x.bash_calls())
        assert "NOT RUN (earlier phase failed)" in r.stdout


def case8(path,bash="/bin/bash"):
    x=rig(path); r=x.invoke("--skip-install",bash=bash,DEMO_HOST_ASSUME_TTY="")
    assert r.returncode==0 and "install: SKIP (--skip-install)" in r.stdout and x.sudo()==[] and not any(c["tty"] for c in x.calls())
    y=rig(path/"no-skip"); r=y.invoke(bash=bash,DEMO_HOST_ASSUME_TTY=""); assert r.returncode==2 and y.calls()==[]


def case9(path,bash="/bin/bash"):
    x=rig(path/"wrong"); r=x.invoke("--skip-install",bash=bash,STATUS_CURRENT=OTHER)
    assert r.returncode!=0 and "status: FAIL" in r.stdout
    y=rig(path/"right"); r=y.invoke("--skip-install",bash=bash); assert r.returncode==0 and "status: PASS" in r.stdout


def case10(path,bash="/bin/bash"):
    x=rig(path/"drill"); r=x.invoke("--skip-install","--drills",bash=bash,DEMO_HOST_CONFIRM_RESTORE="stockdemo")
    assert r.returncode==0 and [c for c in x.bash_calls() if len(c)>1 and c[1]=="restore"]==[["deploy/demo-host/deploy.sh","restore",NEWEST]]
    assert "env -u DEMO_HOST_CONFIRM_RESTORE" in next(c["command"] for c in x.calls() if "deploy.sh restore" in c["command"])
    restored=next(c for c in x.read(x.envlog) if len(c["argv"])>1 and c["argv"][1]=="restore")
    assert restored["confirm"] is None
    y=rig(path/"none"); r=y.invoke("--skip-install","--drills",bash=bash,NO_DUMPS="1"); assert r.returncode!=0 and "drills: FAIL" in r.stdout
    z=rig(path/"skip"); r=z.invoke("--skip-install",bash=bash); assert r.returncode==0 and not any("backup-now" in c for c in z.bash_calls())


def case11(path,bash="/bin/bash"):
    x=rig(path/"unset"); r=x.invoke("--skip-install",bash=bash); assert r.returncode==0 and "public-probe: SKIP (PUBLIC_ADDR not set)" in r.stdout and x.read(x.nclog)==[]
    x=rig(path/"closed"); r=x.invoke("--skip-install",bash=bash,PUBLIC_ADDR="public.example",PROBE_CONTROL_ADDR="control.example")
    assert r.returncode==0 and "public-probe: PASS" in r.stdout and len(x.read(x.nclog))==9
    assert x.read(x.nclog)[0][-2:]==["control.example","30300"]
    x=rig(path/"open"); r=x.invoke("--skip-install",bash=bash,PUBLIC_ADDR="public.example",PROBE_CONTROL_ADDR="control.example",NC_OPEN_PORT="80")
    assert r.returncode!=0 and "public-probe: FAIL" in r.stdout
    x=rig(path/"unresolved"); r=x.invoke("--skip-install",bash=bash,PUBLIC_ADDR="unresolvable.example",PROBE_CONTROL_ADDR="control.example")
    assert r.returncode!=0 and "public-probe: FAIL" in r.stdout and x.read(x.nclog)==[]
    x=rig(path/"control"); r=x.invoke("--skip-install",bash=bash,PUBLIC_ADDR="public.example",PROBE_CONTROL_ADDR="control.example",NC_CONTROL_FAIL="1")
    assert r.returncode!=0 and len(x.read(x.nclog))==1
    x=rig(path/"missing"); r=x.invoke("--skip-install",bash=bash,PUBLIC_ADDR="public.example"); assert r.returncode==2 and x.calls()==[]


def test_rejects_bad_values_before_ssh(tmp_path):case1(tmp_path)
def test_checkout_pins_exact_ref(tmp_path):case2(tmp_path)
def test_checkout_refuses_dirty_foreign_symlink_nested(tmp_path):case3(tmp_path)
def test_checkout_refuses_unknown_ref(tmp_path):case4(tmp_path)
def test_install_phase_rechecks_tree_behaviourally(tmp_path):case5(tmp_path)
def test_no_password_path(tmp_path):case6(tmp_path)
def test_stops_at_first_failure(tmp_path):case7(tmp_path)
def test_skip_install_runs_no_sudo(tmp_path):case8(tmp_path)
def test_deploy_requires_exact_current_line(tmp_path):case9(tmp_path)
def test_drills_restore_newest_dump_drill_only(tmp_path):case10(tmp_path)
def test_public_probe(tmp_path):case11(tmp_path)


def check_deployer_kubeconfig(x, bash="/bin/bash"):
    r = x.invoke("--skip-install", "--drills", bash=bash, DEMO_HOST_CONFIRM_RESTORE="stockdemo")
    assert r.returncode == 0, r.stdout + r.stderr
    calls = [entry for entry in x.read(x.envlog) if entry["argv"][0] == "deploy/demo-host/deploy.sh"]
    assert all(entry["kubeconfig"] == str(x.home / ".kube/config") for entry in calls)
    assert [entry["argv"][1] for entry in calls] == ["deploy", "status", "browser-check", "backup-now", "backups", "restore"]


def test_deployer_phases_receive_kubeconfig(tmp_path, monkeypatch):
    monkeypatch.setenv("KUBECONFIG", "/x")
    x = rig(tmp_path)
    assert "KUBECONFIG" not in x.env()
    check_deployer_kubeconfig(x)


def test_deploy_fails_like_host_without_kubeconfig(tmp_path):
    x = rig(tmp_path)
    x.checkout().mkdir()
    target = x.checkout() / "deploy/demo-host/deploy.sh"
    target.parent.mkdir(parents=True)
    shutil.copy(x.root / "seed/deploy/demo-host/deploy.sh", target)
    prefix = "cd -- tw-stock-demo && "
    command = "bash deploy/demo-host/deploy.sh status"
    message = 'error: error loading config file "/etc/rancher/k3s/k3s.yaml": open /etc/rancher/k3s/k3s.yaml: permission denied'
    for assignment, extra in (("", {}), ('KUBECONFIG="$HOME/.kube/config" && ', {}),
                              ('export KUBECONFIG="$HOME/.kube/other" && ', {}),
                              ("", {"KUBECONFIG": str(x.home / ".kube/config")})):
        r = run([str(x.bin / "ssh"), "host", prefix + assignment + command], input="", env=x.env(**extra))
        assert r.returncode == 25 and message in r.stderr
    r = run([str(x.bin / "ssh"), "host", prefix + 'export KUBECONFIG="$HOME/.kube/config" && ' + command], input="", env=x.env())
    assert r.returncode == 0 and "current:" in r.stdout


def test_install_remote_exports_kubeconfig_under_bash_32(tmp_path, monkeypatch):
    if not re.search(r"version 3\.2", run(["/bin/bash", "--version"]).stdout):
        pytest.skip("/bin/bash is not version 3.2")
    monkeypatch.setenv("KUBECONFIG", "/x")
    x = rig(tmp_path)
    assert "KUBECONFIG" not in x.env()
    check_deployer_kubeconfig(x, bash="/bin/bash")


def test_bash_32(tmp_path):
    if not re.search(r"version 3\.2",run(["/bin/bash","--version"]).stdout):pytest.skip("/bin/bash is not version 3.2")
    for i,fn in enumerate((case1,case2,case7,case10,case11)):fn(tmp_path/str(i),"/bin/bash")


def test_no_host_identifiers():
    paths=(SCRIPT,ROOT/"deploy/demo-host/README.md",pathlib.Path(__file__))
    ipv4=re.compile(r"(?<![\w.])(?!(?:127\.0\.0\.1))(?:\d{1,3}\.){3}\d{1,3}(?![\w.])")
    for p in paths:
        text=p.read_text(); assert not ipv4.search(text)
        assert "."+"ts.net" not in text and "kgi"+"-vm" not in text


def test_make_target(tmp_path):
    bindir=tmp_path/"bin"; bindir.mkdir(); log=tmp_path/"make-bash.jsonl"
    stub=bindir/"bash"
    stub.write_text("#!/usr/bin/env python3\nimport json,os,sys\na=sys.argv[1:]\nif a and a[0]=='-c':os.execv('/bin/bash',['/bin/bash']+a)\nwith open(os.environ['MAKE_BASH_LOG'],'a') as f:f.write(json.dumps(a)+'\\n')\n")
    stub.chmod(0o755); env=os.environ.copy(); env.update(PATH=str(bindir)+os.pathsep+env["PATH"],MAKE_BASH_LOG=str(log))
    a=run(["make","demo-host-install","REF="+REF],cwd=ROOT,env=env); assert a.returncode!=0 and "usage:" in a.stderr
    b=run(["make","demo-host-install","HOST=host"],cwd=ROOT,env=env); assert b.returncode!=0 and "usage:" in b.stderr
    c=run(["make","demo-host-install","HOST=host","REF="+REF,"ARGS=--drills"],cwd=ROOT,env=env); assert c.returncode==0,c.stdout+c.stderr
    assert json.loads(log.read_text().splitlines()[-1])==["deploy/demo-host/install-remote.sh","host",REF,"--drills"]


def test_install_remote_shellcheck():
    tool=shutil.which("shellcheck")
    if not tool:
        if os.environ.get("REQUIRE_SHELLCHECK")=="1":pytest.fail("shellcheck is required but unavailable")
        pytest.skip("shellcheck is not installed")
    r=run([tool,"-S","warning",str(SCRIPT)]); assert r.returncode==0,r.stdout+r.stderr
