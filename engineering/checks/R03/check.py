#!/usr/bin/env python3
import json, os, subprocess, sys, xml.etree.ElementTree as ET
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]; MODULE=ROOT/"foundation"/"java"/"platform-sdk"
def main():
    groups={"AC01":{},"AC02":{},"AC03":{}}; errors=[]
    proc=subprocess.run(["cmd","/c","mvnw.cmd","-B","-q","-f",str(MODULE/"pom.xml"),"clean","verify"],cwd=str(ROOT),capture_output=True,text=True,encoding="utf-8",errors="replace",env=dict(os.environ))
    if proc.returncode!=0: errors.append("mvn exit="+str(proc.returncode)+": "+" ".join(((proc.stdout or "")+(proc.stderr or "")).splitlines()[-8:])[:500])
    cases={}
    for xml in sorted((MODULE/"target"/"surefire-reports").glob("TEST-*.xml")):
        for c in ET.parse(xml).getroot().findall("testcase"):
            cases[c.attrib.get("name","")]=c.find("failure") is None and c.find("error") is None
    for g,p in [("AC01","ac01"),("AC02","ac02"),("AC03","ac03")]:
        found=[n for n in cases if n.startswith(p)]
        if not found: groups[g][p]={"status":"failed","detail":"not run"}
        for n in found: groups[g][n.split("(")[0]]={"status":"passed" if cases[n] else "failed","detail":n}
    fixture=ROOT/"engineering"/"fixtures"/"java-consumer"/"README.md"
    pub=ROOT/"build"/"java"/"sdk-publication"/"README.md"
    ok_static=fixture.is_file() and pub.is_file() and "hh-platform-sdk" in fixture.read_text(encoding="utf-8") and "hh:hh-platform-sdk:1.0.0" in pub.read_text(encoding="utf-8")
    groups["AC01"]["published-consumer-fixture"]={"status":"passed" if ok_static else "failed","detail":"fixtures/java-consumer + build/java/sdk-publication"}
    total=sum(len(v) for v in groups.values()); passed=sum(1 for g in groups.values() for x in g.values() if x["status"]=="passed")
    ok=proc.returncode==0 and not errors and total>0 and total==passed
    print(json.dumps({"task":"R03","ok":ok,"groups":groups,"total_passed":passed,"total_cases":total,"errors":errors,"summary":f"R03 {passed}/{total}"},ensure_ascii=False)); return 0 if ok else 1
if __name__=="__main__": sys.exit(main())
