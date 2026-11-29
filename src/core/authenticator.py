"""Offline RFC 6238 TOTP and local QR provisioning. No network operations."""

import base64
import binascii
import hashlib
from pathlib import Path
import time
from urllib.parse import parse_qsl, urlsplit


class AuthenticatorError(ValueError):
    pass


FIELDS = {"service", "account", "secret", "notes", "algorithm", "digits", "period"}
DIGESTS = {"SHA1": hashlib.sha1, "SHA256": hashlib.sha256, "SHA512": hashlib.sha512}


def validate_entry(entry):
    if not isinstance(entry, dict) or set(entry) != FIELDS:
        raise AuthenticatorError("Invalid authenticator entry.")
    result = dict(entry)
    for field, maximum in (("service", 200), ("account", 320), ("notes", 4096), ("secret", 1024)):
        value = result[field]
        if not isinstance(value, str) or len(value) > maximum or "\x00" in value:
            raise AuthenticatorError("Invalid authenticator field.")
        try:
            value.encode("utf-8")
        except UnicodeError:
            raise AuthenticatorError("Invalid authenticator field.") from None
    result["service"] = result["service"].strip()
    if not result["service"]:
        raise AuthenticatorError("Enter a service name.")
    if (not isinstance(result["algorithm"], str) or result["algorithm"] not in DIGESTS or type(result["digits"]) is not int or result["digits"] != 6
            or type(result["period"]) is not int or result["period"] != 30):
        raise AuthenticatorError("This authenticator supports standard 6-digit, 30-second TOTP using SHA1, SHA256 or SHA512.")
    try:
        token = "".join(result["secret"].split()).upper().rstrip("=")
        raw = base64.b32decode(token + "=" * ((-len(token)) % 8))
        if not 10 <= len(raw) <= 320:
            raise ValueError
        result["secret"] = base64.b32encode(raw).decode("ascii").rstrip("=")
    except (ValueError, binascii.Error):
        raise AuthenticatorError("Enter a valid Base32 secret key (at least 16 characters).") from None
    return result


def parse_totp_uri(uri):
    import pyotp
    if not isinstance(uri, str) or len(uri) > 8192:
        raise AuthenticatorError("Invalid authenticator QR code.")
    try:
        parts = urlsplit(uri)
        if parts.scheme != "otpauth" or parts.netloc != "totp":
            raise AuthenticatorError("Choose a standard otpauth TOTP QR code. HOTP, push login and proprietary transfer QR codes are not supported.")
        parameters = parse_qsl(parts.query, keep_blank_values=True)
        if len({key for key, _ in parameters}) != len(parameters):
            raise AuthenticatorError("Duplicate authenticator parameters are not supported.")
        otp = pyotp.parse_uri(uri)
        if not isinstance(otp, pyotp.TOTP):
            raise AuthenticatorError("Only TOTP accounts are supported.")
        return validate_entry({"service": otp.issuer or "Authenticator", "account": otp.name or "",
            "secret": otp.secret, "notes": "", "algorithm": otp.digest().name.upper(),
            "digits": otp.digits, "period": otp.interval})
    except AuthenticatorError:
        raise
    except (ValueError, TypeError, KeyError):
        # Library errors can contain the provisioning URI; never echo it.
        raise AuthenticatorError("Invalid or unsupported TOTP QR code.") from None


def import_qr_image(path):
    from PIL import Image, UnidentifiedImageError
    import zxingcpp
    try:
        if Path(path).stat().st_size > 20 * 1024 * 1024:
            raise AuthenticatorError("Choose a QR image smaller than 20 MB.")
        with Image.open(path) as image:
            if image.width * image.height > 16_000_000:
                raise AuthenticatorError("Choose a QR image smaller than 16 megapixels.")
            codes = zxingcpp.read_barcodes(image.convert("RGB"), formats=zxingcpp.BarcodeFormats(zxingcpp.BarcodeFormat.QRCode))
        if len(codes) != 1:
            raise AuthenticatorError("Choose an image containing one authenticator QR code.")
        return parse_totp_uri(codes[0].text)
    except AuthenticatorError:
        raise
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
        raise AuthenticatorError("The QR image could not be read. Use a clear local image or enter the secret manually.") from None


def current_code(entry, at_time=None):
    import pyotp
    entry = validate_entry(entry)
    return pyotp.TOTP(entry["secret"], digits=6, interval=30, digest=DIGESTS[entry["algorithm"]]).at(
        int(time.time() if at_time is None else at_time))


def seconds_remaining(at_time=None):
    return 30 - int(time.time() if at_time is None else at_time) % 30
