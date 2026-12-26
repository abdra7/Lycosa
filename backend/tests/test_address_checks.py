"""What is an address at home, for the calls that the controller makes (Sprint 21,
F-16). An IPv6 address can hold an IPv4 one: ::127.0.0.1 and the NAT64 form of
10.0.0.1 were taken for public."""

import ipaddress

import pytest

from app.llm.netpolicy import (
    DEFAULT_LOCAL_NETWORKS,
    PUBLIC_ONLY,
    local_policy,
    parse_networks,
    private_only_policy,
)

# The same list stands in agent/tests/test_address_checks.py: both checks give the same answer.
PUBLIC = """8.8.8.8 1.1.1.1 93.184.216.34 172.32.0.1 192.0.0.9 192.0.0.10
2606:4700:4700::1111 2001:4860:4860::8888 2001:20::1 ::ffff:8.8.8.8 64:ff9b::808:808""".split()
NOT_PUBLIC = """127.0.0.1 127.8.9.1 0.0.0.0 0.1.2.3 10.0.0.1 172.16.0.1 172.31.255.255
192.168.1.1 169.254.169.254 169.254.1.1 100.64.0.1 100.100.100.200 100.127.255.255
192.0.0.192 192.0.0.8 192.0.2.1 198.18.0.1 198.51.100.7 203.0.113.5 224.0.0.1
239.255.255.250 240.0.0.1 255.255.255.255 ::1 :: fe80::1 fe80::1%eth0 fc00::1 fd00::1
fd00:ec2::254 ff02::1 2001:db8::1 ::ffff:127.0.0.1 ::ffff:10.0.0.1
::ffff:169.254.169.254 ::127.0.0.1 ::10.0.0.1 64:ff9b::7f00:1 64:ff9b::a00:1
64:ff9b::a9fe:a9fe 64:ff9b:1::a00:1 2002:7f00:1:: 2002:a00:1:: 2002:808:808::
2001:0:0:0:0:0:0:1 5f00::1 3fff::1 fec0::1 100::1 ::ffff:0:127.0.0.1
not-an-address 127.1 2130706433 0x7f.1 0177.0.0.1""".split()
HOME = parse_networks(DEFAULT_LOCAL_NETWORKS)


@pytest.mark.parametrize("address", PUBLIC)
def test_public(address):
    assert PUBLIC_ONLY.permits(address) and local_policy(HOME).permits(address)
    assert not private_only_policy(HOME).permits(address)


@pytest.mark.parametrize("address", NOT_PUBLIC)
def test_not_public(address):
    assert not PUBLIC_ONLY.permits(address)


@pytest.mark.parametrize("address", NOT_PUBLIC)
def test_an_address_at_home_is_only_allowed_as_what_it_is(address):
    """With the networks at home allowed, for a model on another computer there."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        ip = None
    plain = getattr(ip, "ipv4_mapped", None) or ip
    expected = plain is not None and any(plain in n for n in HOME if n.version == plain.version)
    if address in ("100.100.100.200", "fd00:ec2::254"):  # a cloud's metadata, never
        expected = False
    assert local_policy(HOME).permits(address) is expected
    assert private_only_policy(HOME).permits(address) is expected
