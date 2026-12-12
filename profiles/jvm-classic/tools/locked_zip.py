"""Write classic ZIP archives from fresh payloads and locked member metadata."""

from datetime import datetime
from pathlib import Path
from struct import Struct, error as StructError
import zlib


_LOCAL_HEADER = Struct('<4s5H3I2H')
_CENTRAL_HEADER = Struct('<4s6H3I5H2I')
_DESCRIPTOR = Struct('<4s3I')
_END_RECORD = Struct('<4s4H2IH')
_EXTRA_FIELD = Struct('<HH')
_DATA_DESCRIPTOR = 0x08
_UTF8 = 0x800
_UINT16_MAX = 0xffff
_UINT32_MAX = 0xffffffff


def _filename(name: str, flags: int) -> bytes:
    parts = name.removesuffix('/').split('/')
    if any(part in ('', '.', '..') for part in parts) or any(
        character in name for character in ('\\', ':', '\x00')
    ):
        raise ValueError(f'Unsafe ZIP entry name: {name!r}')
    return name.encode('utf-8' if flags & _UTF8 else 'cp437')


def _dos_datetime(date_time: list[int]) -> tuple[int, int]:
    year, month, day, hour, minute, second = date_time
    stamp = datetime(year, month, day, hour, minute, second)
    if not 1980 <= stamp.year <= 2107 or stamp.second % 2:
        raise ValueError(f'ZIP timestamp is outside DOS date/time precision: {date_time}')
    dos_time = (stamp.hour << 11) | (stamp.minute << 5) | (stamp.second // 2)
    dos_date = ((stamp.year - 1980) << 9) | (stamp.month << 5) | stamp.day
    return dos_time, dos_date


def _extra_fields(encoded: str) -> bytes:
    extra = bytes.fromhex(encoded)
    offset = 0
    while offset < len(extra):
        field_id, length = _EXTRA_FIELD.unpack_from(extra, offset)
        if field_id == 0x0001:
            raise ValueError('ZIP64 extra fields are unsupported')
        offset += _EXTRA_FIELD.size + length
    if offset != len(extra):
        raise ValueError('Truncated ZIP extra field')
    return extra


def _check_classic_range(*values: int) -> None:
    if any(value >= _UINT32_MAX for value in values):
        raise ValueError('ZIP64 sizes and offsets are unsupported')


def write_locked_zip(output: Path, entries: list[dict], payloads: dict[str, bytes],
                     *, comment: bytes = b'', compression_level: int = 6,
                     local_order: list[str] | None = None) -> None:
    """Write central records in lock order with fresh compressed payloads and offsets.

    Local and central records share the locked metadata. Entries with flag
    bit 3 use zero local CRC/size fields and a signed classic data descriptor.
    """
    names = [entry['name'] for entry in entries]
    unique_names = set(names)
    if len(unique_names) != len(names):
        raise ValueError('Duplicate ZIP entry names')
    if unique_names != payloads.keys():
        missing = sorted(unique_names - payloads.keys())
        unexpected = sorted(payloads.keys() - unique_names)
        raise ValueError(f'ZIP payload inventory mismatch: missing={missing}, unexpected={unexpected}')
    if len(entries) >= _UINT16_MAX:
        raise ValueError('ZIP64 entry counts are unsupported')
    if not isinstance(comment, bytes) or len(comment) > _UINT16_MAX:
        raise ValueError('ZIP archive comment must fit in a classic ZIP comment field')

    if type(compression_level) is not int or not 0 <= compression_level <= 9:
        raise ValueError('ZIP compression level must be an integer from zero to nine')
    if local_order is None:
        local_order = names
    if (not isinstance(local_order, list) or
            any(not isinstance(name, str) for name in local_order) or
            len(local_order) != len(names) or set(local_order) != unique_names):
        raise ValueError('ZIP local order must contain each locked member exactly once')
    entries_by_name = {entry['name']: entry for entry in entries}
    local_records = []
    central_by_name = {}
    offset = 0
    for name in local_order:
        entry = entries_by_name[name]
        method = entry['compress_type']
        flags = entry['flag_bits']
        if flags & ~(_UTF8 | _DATA_DESCRIPTOR):
            raise ValueError(f'Unsupported ZIP flags for {name!r}: {flags:#x}')
        payload = payloads[name]
        if not isinstance(payload, bytes):
            raise ValueError(f'ZIP payload for {name!r} must be bytes')
        _check_classic_range(len(payload), offset)
        if method == 0:
            compressed = payload
        elif method == 8:
            compressor = zlib.compressobj(compression_level, zlib.DEFLATED, -15)
            compressed = compressor.compress(payload) + compressor.flush()
        else:
            raise ValueError(f'Unsupported ZIP compression method for {name!r}: {method}')

        _check_classic_range(len(compressed))
        crc = zlib.crc32(payload)
        sizes = (crc, len(compressed), len(payload))
        descriptor = bool(flags & _DATA_DESCRIPTOR)
        try:
            filename = _filename(name, flags)
            extra = _extra_fields(entry['extra'])
            member_comment = bytes.fromhex(entry['comment'])
            timestamp = _dos_datetime(entry['date_time'])
            system = entry['create_system']
            create = entry['create_version']
            extract = entry['extract_version']
            if any(not 0 <= field <= 255 for field in (system, create, extract)):
                raise ValueError('ZIP version and system fields must each fit in one byte')
            made_by = (system << 8) | create
            local_header = _LOCAL_HEADER.pack(
                b'PK\x03\x04', extract, flags, method, *timestamp,
                *((0, 0, 0) if descriptor else sizes), len(filename), len(extra),
            )
            central_header = _CENTRAL_HEADER.pack(
                b'PK\x01\x02', made_by, extract, flags, method, *timestamp, *sizes,
                len(filename), len(extra), len(member_comment), 0,
                entry['internal_attr'], entry['external_attr'], offset,
            )
        except (StructError, ValueError) as exc:
            raise ValueError(f'Invalid ZIP metadata for {name!r}: {exc}') from exc

        data_descriptor = _DESCRIPTOR.pack(b'PK\x07\x08', *sizes) if descriptor else b''
        local_record = (local_header, filename, extra, compressed, data_descriptor)
        central_by_name[name] = central_header + filename + extra + member_comment
        local_records.append(local_record)
        offset += sum(map(len, local_record))

    central_records = [central_by_name[name] for name in names]
    central_size = sum(map(len, central_records))
    _check_classic_range(offset, central_size, offset + central_size)
    end_record = _END_RECORD.pack(
        b'PK\x05\x06', 0, 0, len(entries), len(entries), central_size, offset, len(comment),
    )
    with output.open('wb') as archive:
        for record in local_records:
            archive.writelines(record)
        archive.writelines(central_records)
        archive.write(end_record)
        archive.write(comment)
