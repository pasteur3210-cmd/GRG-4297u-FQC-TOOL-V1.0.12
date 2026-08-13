from __future__ import annotations
BRIDGE_VLAN160={
 'profile_name':'Bridge VLAN 160','index':0,'applicationtype':2,'cmode':0,'brmode':3,'vlan':1,'vid':160,'vprio':1,'mVid':160,'enable':1,'mtu':2000,'IpProtocol':3
}
FACTORY_PRECHECK={'index':0,'cmode':2,'vlan':0}

def compare_config(actual,expected):
    issues=[]
    for key,val in expected.items():
        if key in {'profile_name','index'}: continue
        got=getattr(actual,key,None)
        if got!=val: issues.append({'field':key,'expected':val,'actual':got})
    return issues
