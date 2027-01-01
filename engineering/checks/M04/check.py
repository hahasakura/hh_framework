#!/usr/bin/env python3
import json, os, subprocess, sys, xml.etree.ElementTree as ET
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]; MODULE=ROOT/"platform"/"approval"/"definition"
def main():
    groups={"AC01":{},"AC02":{}}; errors=[]
    proc=subprocess.run(["cmd","/c","mvnw.cmd","-B","-q","-f",str(MODULE/"pom.xml"),"clean","verify"],cwd=str(ROOT),capture_output=True,text=True,encoding="utf-8",errors="replace",env=dict(os.environ))
    if proc.returncode!=0: errors.append("mvn exit="+str(proc.returncode)+": "+" ".join(((proc.stdout or "")+(proc.stderr or "")).splitlines()[-8:])[:500])
    cases={}
    for xml in sorted((MODULE/"target"/"surefire-reports").glob("TEST-*.xml")):
        for c in ET.parse(xml).getroot().findall("testcase"):
            cases[c.attrib.get("name","")]=c.find("failure") is None and c.find("error") is None
    for g,p in [("AC01","ac01"),("AC02","ac02")]:
        found=[n for n in cases if n.startswith(p)]
        if not found: groups[g][p]={"status":"failed","detail":"not run"}
        for n in found: groups[g][n.split("(")[0]]={"status":"passed" if cases[n] else "failed","detail":n}
    page=MODULE/"web"/"DefinitionPage.tsx"
    groups["AC01"]["definition-page-published-readonly"]={"status":"passed" if page.is_file() and "已发布版本只读" in page.read_text(encoding="utf-8") else "failed","detail":"DefinitionPage.tsx"}
    total=sum(len(v) for v in groups.values()); passed=sum(1 for g in groups.values() for x in g.values() if x["status"]=="passed")
    ok=proc.returncode==0 and not errors and total>0 and total==passed
    print(json.dumps({"task":"M04","ok":ok,"groups":groups,"total_passed":passed,"total_cases":total,"errors":errors,"summary":f"M04 {passed}/{total}"},ensure_ascii=False)); return 0 if ok else 1
if __name__=="__main__": sys.exit(main())
