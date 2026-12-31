#!/usr/bin/env python3
import json, os, subprocess, sys, xml.etree.ElementTree as ET
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]; MODULE=ROOT/"platform"/"audit"; MAIN=MODULE/"src"/"main"/"java"/"hh"/"audit"/"infrastructure"/"AuditReceiver.java"
def cases():
    out={}
    for xml in sorted((MODULE/"target"/"surefire-reports").glob("TEST-*.xml")):
        for c in ET.parse(xml).getroot().findall("testcase"):
            out[c.attrib.get("name","")]=c.find("failure") is None and c.find("error") is None
    return out
def main():
    groups={k:{} for k in ["AC01","AC02","AC03","AC04","V3-B05","EC331","EC332-P10-01","EC332"]}
    errors=[]; proc=subprocess.run(["cmd","/c","mvnw.cmd","-B","-q","-f",str(MODULE/"pom.xml"),"verify"],cwd=str(ROOT),capture_output=True,text=True,encoding="utf-8",errors="replace",env=dict(os.environ))
    if proc.returncode!=0: errors.append("mvn exit="+str(proc.returncode)+": "+" ".join(((proc.stdout or "")+(proc.stderr or "")).splitlines()[-10:])[:600])
    c=cases()
    def m(p): return {n.split("(")[0]:{"status":"passed" if c[n] else "failed","detail":n} for n in c if n.startswith(p)}
    def ok(p): x=m(p); return bool(x) and all(v["status"]=="passed" for v in x.values())
    for g,p in [("AC01","ac01"),("AC02","ac02"),("AC03","ac03"),("AC04","ac04")]: groups[g]=m(p)
    src=MAIN.read_text(encoding="utf-8") if MAIN.exists() else ""
    groups["V3-B05"]={"local-facts-traceable":{"status":"passed" if ok("ac03") and "pending" in src else "failed","detail":"ac03"},"recovery-deliver-once":{"status":"passed" if ok("ac03") else "failed","detail":"ac03"}}
    groups["EC331"]={"redelivery-idempotent":{"status":"passed" if ok("ac01") else "failed","detail":"ac01"},"failure-separate":{"status":"passed" if ok("ac01") and ok("ac02") else "failed","detail":"ac01/ac02"}}
    good=ok("ec332P10") and "setReceiverAvailable" in src and "setLocalLogAvailable" in src
    for k in ["local-failure","offline","malformed","backlog","log-failure"]: groups["EC332-P10-01"][k]={"status":"passed" if good else "failed","detail":"ec332P10_01:"+k}
    groups["EC332"]={"audit-facts-once-and-fail-closed":{"status":"passed" if good and ok("ac03") and ok("ac04") else "failed","detail":"EC332-P10-01/AC03/AC04"}}
    total=sum(len(v) for v in groups.values()); passed=sum(1 for g in groups.values() for v in g.values() if v["status"]=="passed")
    goodall=proc.returncode==0 and not errors and total>0 and total==passed
    print(json.dumps({"task":"P10","ok":goodall,"groups":groups,"total_passed":passed,"total_cases":total,"errors":errors,"summary":f"P10 {passed}/{total}"},ensure_ascii=False)); return 0 if goodall else 1
if __name__=="__main__": sys.exit(main())
