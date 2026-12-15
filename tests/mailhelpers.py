from email.message import EmailMessage

AUTH_GOOD = ("mx.google.com; dkim=pass header.i=@pg27.mesaschool.co header.s=g1; "
             "spf=pass smtp.mailfrom=squad_1@pg27.mesaschool.co; dmarc=pass (p=NONE sp=NONE dis=NONE) header.from=pg27.mesaschool.co")
AUTH_DKIM_FAIL = "mx.google.com; dkim=fail header.i=@pg27.mesaschool.co; dmarc=fail header.from=pg27.mesaschool.co"
KARTHIK = "squad_1@pg27.mesaschool.co"


def mkmail(frm=KARTHIK, display="", subject="Change to pilot", body="Please reduce the position cap to 5%.",
           ar=(AUTH_GOOD,), mid="<m1@pg27.mesaschool.co>", html=None, extra=None, attach=False):
    m = EmailMessage()
    for a in ar:
        m["Authentication-Results"] = a
    m["From"] = ('"%s" <%s>' % (display, frm)) if display else frm
    m["To"] = "pilot@example.com"
    m["Subject"] = subject
    m["Message-ID"] = mid
    for k, v in (extra or {}).items():
        m[k] = v
    m.set_content(body)
    if html:
        m.add_alternative(html, subtype="html")
    if attach:
        m.add_attachment(b"data", maintype="application", subtype="octet-stream", filename="x.bin")
    return m.as_bytes()
