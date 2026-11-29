class ZLangError(Exception):
    def __init__(self, message, line=0, column=0, path=""):
        self.message = message
        self.line = line
        self.column = column
        self.path = path
        location = ""
        if line:
            location = " at line %d column %d" % (line, column)
        prefix = ""
        if path:
            prefix = path + ": "
        super().__init__(prefix + message + location)

    def render(self):
        text = self.message
        if self.line:
            text = "%s:%d:%d: %s" % (self.path or "<z>", self.line, self.column, self.message)
        elif self.path:
            text = "%s: %s" % (self.path, self.message)
        return text
