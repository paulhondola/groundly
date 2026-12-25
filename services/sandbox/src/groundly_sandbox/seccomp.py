"""The system-call filter of a Linux run, as classic BPF for bubblewrap's `--seccomp`. It closes
what namespaces leave open: the key store, the channel to a virtual machine's host, the kernel's
crypto sockets, io_uring, tracing and mounting."""

import struct

_ALLOW = 0x7FFF0000
_ERRNO = 0x00050000
# Linux's numbers, whatever this computer's `errno` module says.
_EPERM, _ENOSYS, _EAFNOSUPPORT = 1, 38, 97
_LOAD, _EQUAL, _AT_LEAST, _RETURN = 0x20, 0x15, 0x35, 0x06
_X32 = 0x40000000
_FAMILIES = (1, 2, 10, 16)  # unix, IPv4, IPv6, netlink

# add_key, request_key, keyctl
# ptrace, process_vm_readv, process_vm_writev, kcmp, pidfd_getfd
# bpf, perf_event_open, userfaultfd
# io_uring_setup, _enter, _register: "not implemented", so that programs fall back
# mount, umount2, pivot_root
# open_tree, move_mount, fsopen, fsconfig, fsmount, fspick, mount_setattr, open_tree_attr
_X86_64 = (
    (248, 249, 250)
    + (101, 310, 311, 312, 438)
    + (321, 298, 323)
    + (425, 426, 427)
    + (165, 166, 155)
    + (428, 429, 430, 431, 432, 433, 442, 467)
)
_AARCH64 = (
    (217, 218, 219)
    + (117, 270, 271, 272, 438)
    + (280, 241, 282)
    + (425, 426, 427)
    + (40, 39, 41)
    + (428, 429, 430, 431, 432, 433, 442, 467)
)
# the audit architecture, the refused calls, `socket` and `socketpair`
_MACHINES = {
    "x86_64": (0xC000003E, _X86_64, (41, 53)),
    "aarch64": (0xC00000B7, _AARCH64, (198, 199)),
}


def program(machine: str) -> bytes:
    """A jump's two targets count the instructions to skip when it holds and when it does not."""
    arch, refused, (socket, socketpair) = _MACHINES[machine]

    def op(code: int, value: int, held: int = 0, failed: int = 0) -> bytes:
        return struct.pack("<HBBI", code, held, failed, value)

    refuse = op(_RETURN, _ERRNO | _EPERM)
    # Another architecture's calls have other numbers, so none of them passes.
    rules = [op(_LOAD, 4), op(_EQUAL, arch, held=1), refuse, op(_LOAD, 0)]
    if machine == "x86_64":
        rules += [op(_AT_LEAST, _X32, failed=1), refuse]
    for number in refused:
        rules += [op(_EQUAL, number, failed=1), op(_RETURN, _ERRNO | _ENOSYS)]
    rules += [
        op(_EQUAL, socket, held=2),
        op(_EQUAL, socketpair, held=1),
        op(_RETURN, _ALLOW),
        op(_LOAD, 16),  # the low half of the first argument: the family
    ]
    for index, family in enumerate(_FAMILIES):
        rules.append(op(_EQUAL, family, held=len(_FAMILIES) - index))
    rules += [op(_RETURN, _ERRNO | _EAFNOSUPPORT), op(_RETURN, _ALLOW)]
    return b"".join(rules)
