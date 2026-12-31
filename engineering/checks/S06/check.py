#!/usr/bin/env python3
import json, os, subprocess, sys, xml.etree.ElementTree as ET
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]; MODULE=ROOT/"platform"/"jobs"
def main():
    groups={k:{} for k in ["AC01","AC02","AC03","AC04","V3-B04"]}; errors=[]
    proc=subprocess.run(["cmd","/c","mvnw.cmd","-B","-q","-f",str(MODULE/"pom.xml"),"verify"],cwd=str(ROOT),capture_output=True,text=True,encoding="utf-8",errors="replace",env=dict(os.environ))
    if proc.returncode!=0: errors.append("mvn exit="+str(proc.returncode)+": "+" ".join(((proc.stdout or "")+(proc.stderr or "")).splitlines()[-8:])[:500])
    cases={}
    for xml in sorted((MODULE/"target"/"surefire-reports").glob("TEST-*.xml")):
        for c in ET.parse(xml).getroot().findall("testcase"):
            cases[c.attrib.get("name","")]=c.find("failure") is None and c.find("error") is None
    def m(p):
        out={n.split("(")[0]:{"status":"passed" if cases[n] else "failed","detail":n} for n in cases if n.startswith(p)}
        if not out: out[p]={"status":"failed","detail":"not run"}
        return out
    def ok(p): return all(v["status"]=="passed" for v in m(p).values())
    groups["AC01"]=m("ac01"); groups["AC02"]=m("ac02"); groups["AC03"]=m("ac03"); groups["AC04"]=m("ac04")
    good=ok("ac03")
    groups["V3-B04"]={"stale-generation-rejected":{"status":"passed" if good else "failed","detail":"ac03"},"tenant-pause-stops-claim-and-side-effects":{"status":"passed" if good else "failed","detail":"ac03"}}
    total=sum(len(v) for v in groups.values()); passed=sum(1 for v in groups.values() for x in v.values() if x["status"]=="passed")
    okall=proc.returncode==0 and not errors and total>0 and total==passed
    print(json.dumps({"task":"S06","ok":okall,"groups":groups,"total_passed":passed,"total_cases":total,"errors":errors,"summary":f"S06 {passed}/{total}"},ensure_ascii=False)); return 0 if okall else 1
if __name__=="__main__": sys.exit(main())
