"""Qt documents for model-authored Markdown."""
from PySide6.QtGui import QImage,QTextDocument


class InertMarkdownDocument(QTextDocument):
    def loadResource(self, resource_type, url):
        # Attachments are rendered separately from model-authored text.
        if resource_type==QTextDocument.ResourceType.ImageResource:
            placeholder=QImage(1,1,QImage.Format.Format_ARGB32)
            placeholder.fill(0)
            return placeholder
        return ''
