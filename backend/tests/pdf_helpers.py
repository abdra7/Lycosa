"""PDF files made by hand for the tests: pages of text, and pages that are only a picture."""

from io import BytesIO

from pypdf import PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    NumberObject,
)

PICTURE = object()  # a page without text, as a scanner makes it
BLANK = None


def pdf(*pages: object) -> bytes:
    writer = PdfWriter()
    for content in pages:
        page = writer.add_blank_page(width=300, height=200)
        if content is BLANK:
            continue
        stream = DecodedStreamObject()
        if content is PICTURE:
            image = DecodedStreamObject()
            image.set_data(bytes([255, 0, 0, 255]))
            image.update(
                {
                    NameObject("/Type"): NameObject("/XObject"),
                    NameObject("/Subtype"): NameObject("/Image"),
                    NameObject("/Width"): NumberObject(2),
                    NameObject("/Height"): NumberObject(2),
                    NameObject("/ColorSpace"): NameObject("/DeviceGray"),
                    NameObject("/BitsPerComponent"): NumberObject(8),
                }
            )
            objects = DictionaryObject({NameObject("/Im0"): writer._add_object(image)})
            page[NameObject("/Resources")] = DictionaryObject({NameObject("/XObject"): objects})
            stream.set_data(b"q 300 0 0 200 0 0 cm /Im0 Do Q")
        else:
            font = DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                }
            )
            fonts = DictionaryObject({NameObject("/F1"): writer._add_object(font)})
            page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): fonts})
            lines = str(content).encode("latin-1").split(b"\n")
            shown = b" ".join(b"(" + line + b") Tj T*" for line in lines)
            stream.set_data(b"BT /F1 12 Tf 14 TL 20 170 Td " + shown + b" ET")
        page[NameObject("/Contents")] = ArrayObject([writer._add_object(stream)])
    out = BytesIO()
    writer.write(out)
    return out.getvalue()
