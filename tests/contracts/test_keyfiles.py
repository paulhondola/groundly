"""Which files are keys or credentials: they are never indexed and never backed up."""

from groundly_contracts.keyfiles import SECRET_NAMES, SECRET_SUFFIXES, is_key_file


def test_key_files_are_known_by_name():
    for suffix in SECRET_SUFFIXES:
        assert is_key_file(f"a{suffix}") and is_key_file(f"A{suffix.upper()}")
    for name in SECRET_NAMES:
        assert is_key_file(name) and is_key_file(f"home/.ssh/{name}")
    assert is_key_file("unit1/server.pem")
    for other in ("keys.pdf", "id_rsa.pub", "ID_RSA", "unit1.pem/notes.md"):
        assert not is_key_file(other)
