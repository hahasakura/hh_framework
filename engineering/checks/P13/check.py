#!/usr/bin/env python3
import json, os, subprocess, sys, xml.etree.ElementTree as ET
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]; MODULE=ROOT/"platform"/"identity"/"bootstrap"
def main():
    groups={k:{} for k in ["AC01","AC02","AC03","AC04","V3-A06","V3-D05"]}; errors=[]
    proc=subprocess.run(["cmd","/c","mvnw.cmd","-B","-q","-f",str(MODULE/"pom.xml"),"clean","verify"],cwd=str(ROOT),capture_output=True,text=True,encoding="utf-8",errors="replace",env=dict(os.environ))
    if proc.returncode!=0: errors.append("mvn exit="+str(proc.returncode)+": "+" ".join(((proc.stdout or "")+(proc.stderr or "")).splitlines()[-8:])[:500])
    cases={}
    for xml in sorted((MODULE/"target"/"surefire-reports").glob("TEST-*.xml")):
        for c in ET.parse(xml).getroot().findall("testcase"):
            cases[c.attrib.get("name","")]=c.find("failure") is None and c.find("error") is None
    def m(p):
        out={n.split("(")[0]:{"status":"passed" if cases[n] else "failed","detail":n} for n in cases if n.startswith(p)}
        if not out: out[p]={"status":"failed","detail":"not run"}
        return out
    groups["AC01"]=m("ac01"); groups["AC02"]=m("ac02"); groups["AC03"]=m("ac03"); groups["AC04"]=m("ac04")
    groups["V3-A06"]={"dual-replica-refresh-once-and-reuse-revoke":{"status":"passed" if all(v["status"]=="passed" for v in groups["AC02"].values()) else "failed","detail":"ac02"}}
    groups["V3-D05"]={"concurrent-activation-once-and-no-second-admin":{"status":"passed" if all(v["status"]=="passed" for v in groups["AC04"].values()) else "failed","detail":"ac04"}}
    total=sum(len(v) for v in groups.values()); passed=sum(1 for v in groups.values() for x in v.values() if x["status"]=="passed")
    ok=proc.returncode==0 and not errors and total>0 and total==passed
    print(json.dumps({"task":"P13","ok":ok,"groups":groups,"total_passed":passed,"total_cases":total,"errors":errors,"summary":f"P13 {passed}/{total}"},ensure_ascii=False)); return 0 if ok else 1
if __name__=="__main__": sys.exit(main())
