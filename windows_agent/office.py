"""Write only to freshly created Office documents, without keystrokes."""

def write_document(apps, name, text):
    names = {'word': 'Word', 'excel': 'Excel', 'powerpoint': 'PowerPoint'}
    if name not in names or (apps.allowed_apps is not None and name not in apps.allowed_apps):
        return False, 'That Office app is unavailable.', {}
    label = names[name]
    try:
        import pythoncom
        from win32com.client import DispatchEx
        pythoncom.CoInitialize()
        try:
            office = DispatchEx(label + '.Application')
            office.Visible = True
            if name == 'word':
                doc = office.Documents.Add()
                doc.Content.Text = text
                value = doc.Content.Text.removesuffix('\r')
            elif name == 'excel':
                book = office.Workbooks.Add()
                cell = book.Worksheets(1).Range('A1')
                cell.NumberFormat = '@'
                cell.Value2 = text
                value = cell.Value2
            else:
                slides = office.Presentations.Add()
                slide = slides.Slides.Add(1, 12)
                box = slide.Shapes.AddTextbox(1, 40, 50, 620, 300)
                box.TextFrame.TextRange.Text = text
                value = box.TextFrame.TextRange.Text
            if str(value).splitlines() != text.splitlines():
                return False, f'Please check {label}. I could not verify the text.', {}
            return True, f'I added your text to a new {label} document. It’s still unsaved.', {}
        finally:
            pythoncom.CoUninitialize()
    except Exception:
        return False, f'I couldn’t write to {label}. Check that the desktop app is installed and activated.', {}
