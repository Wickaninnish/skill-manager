"""LAN host identity. TLS keys stay beside the private team database."""

from datetime import UTC, datetime, timedelta

from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

ERRORS = (
    InvalidSignature,
    UnsupportedAlgorithm,
    x509.DuplicateExtension,
    x509.ExtensionNotFound,
    x509.UnsupportedGeneralNameType,
)
_PEM = serialization.Encoding.PEM
_DER = serialization.Encoding.DER


def _pem(key, cert):
    return key.private_bytes(
        _PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ) + cert.public_bytes(_PEM)


def create(ip):
    now = datetime.now(UTC)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Skill Manager LAN")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=10))
        .not_valid_after(now + timedelta(days=365))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(key, hashes.SHA256())
    )
    return key, cert.public_bytes(_DER), _pem(key, cert)


def _public(cert, ip):
    key = cert.public_key()
    extension = cert.extensions.get_extension_for_class
    if (
        not isinstance(key, ec.EllipticCurvePublicKey)
        or not isinstance(key.curve, ec.SECP256R1)
        or extension(x509.SubjectAlternativeName).value
        != x509.SubjectAlternativeName([x509.IPAddress(ip)])
        or extension(x509.BasicConstraints).value.ca
        or not extension(x509.KeyUsage).value.digital_signature
        or ExtendedKeyUsageOID.SERVER_AUTH not in extension(x509.ExtendedKeyUsage).value
        or datetime.now(UTC) < cert.not_valid_before_utc
    ):
        raise ValueError
    cert.verify_directly_issued_by(cert)
    return key


def load(raw, ip):
    key = serialization.load_pem_private_key(raw, password=None)
    cert = x509.load_pem_x509_certificate(raw)
    public = _public(cert, ip)
    if (
        not isinstance(key, ec.EllipticCurvePrivateKey)
        or key.public_key() != public
        or _pem(key, cert) != raw
    ):
        raise ValueError
    if cert.not_valid_after_utc <= datetime.now(UTC):
        return None, None
    return key, cert.public_bytes(_DER)


def sign(key, message):
    return key.sign(message, ec.ECDSA(hashes.SHA256()))


def verify(der, ip, message, signature):
    cert = x509.load_der_x509_certificate(der)
    if cert.public_bytes(_DER) != der or cert.not_valid_after_utc <= datetime.now(UTC):
        raise ValueError
    _public(cert, ip).verify(signature, message, ec.ECDSA(hashes.SHA256()))
