"""Run with python tests/calibration_sim.py PATH_TO_LINE_BUFFERED_CALIB_SIM."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import calibration as c

sim=c.Simulator(sys.argv[1])


def call(a,d=None):
    r=c.execute(sim,a,d)
    assert not r["code"],(a,r)
    return r["value"]


try:
    info=call(1)
    call(17,0)
    assert call(8)["flags"]&128
    call(17,1)
    assert not call(8)["flags"]&128
    call(16,"Кухня")
    assert call(10)[2]["name"]=="Кухня"
    sim.line("music silence")
    sim.line("run 1500")
    call(12,2)
    sim.line("run 1500")
    assert call(8)["active"]==2
    sim.line("music noise")
    sid=call(2)
    call(4,dict(session=sid,args=[1,1,0,info["low"],0]))
    sim.line("run 1700")
    s=call(8)
    assert s["mode"]==4 and s["reason"]==5,s
    p=call(11,2)
    sid=call(2)
    call(4,dict(session=sid,args=[3,3,1,info["low"],info["fmin"]]))
    call(5,dict(session=sid,args=[-150,800]))
    call(6)
    p.update(slope=24,cut=800,rows=[[120,10,100]])
    packet=dict(session=sid,profile=p)
    call(13,packet)
    call(9,dict(session=sid,args=[1]))
    sim.line("flash fail")
    assert c.execute(sim,14,packet)["code"]==4
    assert call(8)["mode"]!=4
    sim.line("flash ok")
    call(14,packet)
    assert call(11,2)["cut"]==800
    assert call(8)["mode"]==4
    print("calib_sim OK")
finally:
    sim.close()
