"""SB16 preset extensions, DFE_proto fd77d89 sections 26.1–2."""
import struct

STORAGE, CAPTURE, MANAGE, NOW = (1 << n for n in (15, 24, 26, 27))


def require(test):
    if not test:
        raise ValueError("Invalid preset payload")


def tags(data):
    fields = {}
    while data:
        require(len(data) >= 2)
        key, size = data[:2]
        require(key not in fields and len(data) >= size + 2)
        fields[key] = data[2:2+size]
        data = data[2+size:]
    return fields


def status(op, phase, result, token, pid):
    require(1 <= op <= 4 and 1 <= phase <= 4 and any(token))
    require((phase == 4) == bool(result))
    return dict(operation=op, phase=phase, result=result,
                request_id=token.hex(), preset_id=pid.hex())


def event(data):
    require(data[:1] == b'K')
    fields = tags(data[1:])
    for tag, size in zip((54,64,65,66,67), (16,16,1,1,1)):
        require(len(fields.get(tag,b'')) == size)
    return status(fields[65][0], fields[66][0], fields[67][0], fields[64], fields[54])


def metadata(data):
    require(len(data) >= 12)
    first, count, left, size, maximum = struct.unpack_from('<HHHIH', data)
    data = data[12:]
    for _ in range(count):
        require(len(data) >= 17 and 1 <= data[16] <= 31 and len(data) >= 17+data[16])
        data = data[17+data[16]:]
    fields = tags(data)
    if first or not any(k in fields for k in range(64,68)):
        return {}
    for key, n in enumerate((55,59,35,64),64):
        require(len(fields.get(key,b'')) == n)
    slots, active, last, committed = (fields[k] for k in range(64,68))
    require(slots[0] == committed[0] == 3)
    users, markers = {}, {}
    for number, pid, used in struct.iter_unpack('<B16sB',slots[1:]):
        require(number in (1,2,3) and used <= 1 and number not in users and any(pid))
        users[number] = dict(id=pid.hex(), populated=bool(used))
    require(len({u['id'] for u in users.values()}) == 3)
    for number, token, crc in struct.iter_unpack('<B16sI',committed[1:]):
        require(number in users and number not in markers)
        markers[number] = dict(request_id=token.hex(), crc=crc)
    result = dict(first_index=first, left=left, max_size=size, max_presets=maximum,
                  slots=[users[i] for i in (1,2,3)], committed=markers,
                  last=status(*last[:3],last[3:19],last[19:]) if any(last) else None)
    for offset, label in enumerate(('active','durable','restored')):
        kind=active[offset*17]
        pid=active[offset*17+1:offset*17+17]
        require(kind <= 2 and (kind != 0 or not any(pid)))
        result[label] = pid.hex() if kind else None
    dirty,pending,skipped,revision=struct.unpack_from('<BBHI',active,51)
    require(dirty <= 2)
    return dict(result, dirty=dirty, pending_flags=pending,
                restore_skipped=skipped, state_revision=revision)


def validate(op, data):
    if op != 'save':
        require(data[:2] == bytes((2,1 if op=='rename' else 2)))
        data=data[2:]
    require(len(data)>=32 and any(data[16:32]) and data[:16]!=data[16:32])
    data=data[32:]
    if op!='delete':
        require(data and int(op=='rename')<=data[0]<=31 and len(data)>data[0])
        name=data[1:data[0]+1].decode()
        require(all(ord(ch)>=32 and ord(ch)!=127 for ch in name))
        data=data[1+data[0]:]
    for k,v in tags(data).items():
        require((k==68 and v in (bytes([0]),bytes([1]))) or
                (op=='save' and k==62 and len(v)==4))


def command(bits, op, pid, token, name, now):
    require(bits & STORAGE and bits & CAPTURE and op in ('save','rename','delete'))
    require(len(pid)==len(token)==16 and (not now or bits & NOW))
    if op=='delete' and not bits & MANAGE:
        require(not now)
        return 0x57,pid
    require(op=='save' or bits & MANAGE)
    data = b'' if op=='save' else bytes((2,1 if op=='rename' else 2))
    data += pid+token
    if op!='delete':
        raw=name.encode()
        require(len(raw)<=31)
        data+=bytes([len(raw)])+raw
    if bits & NOW:
        data+=bytes((68,1,int(now)))
    validate(op,data)
    return (0x5e if op=='save' else 0x5f),data
