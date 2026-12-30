"""Splits any text into words as Lute does.

Lute's own parsers are used if Anki's Python can import them. Otherwise the
rules of Lute's parser for languages with spaces, which only need the language
settings in Lute's database, are applied here.
"""
import re
import sys


class LuteParserTokenizer:
    """Uses one of Lute's parsers."""

    def __init__(self, parser, settings):
        self.parser = parser
        # the attributes Lute's parsers expect from a language
        self.__dict__.update(settings)

    def tokenize(self, text, onlyWords=True):
        return [t.token for t in self.parser.get_parsed_tokens(text, self)
                if t.is_word or not onlyWords]

    def lowercase(self, text):
        return self.parser.get_lowercase(text)


class SpaceDelimitedTokenizer:
    """Same results as Lute's SpaceDelimitedParser and TurkishParser."""

    def __init__(self, settings, turkish):
        self.turkish = turkish
        self.substitutions = []
        for s in settings['character_substitutions'].split('|'):
            parts = s.strip().split('=')
            if len(parts) >= 2 and parts[0].strip():
                self.substitutions.append((parts[0].strip(), parts[1].strip()))
        wordCharacters = settings['word_characters'].strip()
        word = f'[{wordCharacters}]+' if wordCharacters else r'[^\W\d_]+'
        exceptions = settings['exceptions_split_sentences'].replace('.', '\\.').strip()
        self.word = re.compile(f'{exceptions}|{word}' if exceptions else word, re.IGNORECASE)

    def tokenize(self, text, onlyWords=True):
        text = re.sub(' +', ' ', text).replace('\u200b', '')
        for old, new in self.substitutions:
            text = text.replace(old, new)
        text = text.replace('\r\n', '\n').replace('{', '[').replace('}', ']')
        tokens = []
        for n, paragraph in enumerate(text.split('\n')):
            if n > 0 and not onlyWords:
                tokens.append('\u00b6')
            position = 0
            for m in self.word.finditer(paragraph):
                if m.start() > position and not onlyWords:
                    tokens.append(paragraph[position:m.start()])
                if m.group():
                    tokens.append(m.group())
                position = m.end()
            if position < len(paragraph) and not onlyWords:
                tokens.append(paragraph[position:])
        return tokens

    def lowercase(self, text):
        if self.turkish:
            text = text.replace('İ', 'i').replace('I', 'ı')
        return text.lower()


def importLuteParser(db, parserType, luteSourcePath):
    if luteSourcePath and luteSourcePath not in sys.path:
        sys.path.append(luteSourcePath)  # last: Anki's own modules come first
    import lute.parse.registry as registry
    if parserType == 'japanese':
        from lute.settings.current import current_settings
        row = db.execute("SELECT StValue FROM settings WHERE StKey='mecab_path'").fetchone()
        current_settings['mecab_path'] = (row[0] if row else '') or ''
    elif parserType.startswith('lute_'):
        registry.init_parser_plugins()
    return registry.get_parser(parserType)


def createTokenizer(db, languageId, luteSourcePath=None):
    """A tokenizer for a language of Lute's database, None if not available."""
    row = db.execute("""SELECT LgCharacterSubstitutions, LgRegexpSplitSentences,
        LgExceptionsSplitSentences, LgRegexpWordCharacters, LgParserType
        FROM languages WHERE LgID=?""", (languageId,)).fetchone()
    if row is None:
        return None
    settings = dict(zip(('character_substitutions', 'regexp_split_sentences',
                         'exceptions_split_sentences', 'word_characters'),
                        (v or '' for v in row)))
    parserType = row[4] or 'spacedel'
    try:
        return LuteParserTokenizer(importLuteParser(db, parserType, luteSourcePath), settings)
    except Exception as e:  # Lute or one of its dependencies is not installed
        if parserType in ('spacedel', 'turkish'):
            return SpaceDelimitedTokenizer(settings, turkish=parserType == 'turkish')
        print(f'FlashLute: no Lute tokenizer for {parserType}: {e}')
        return None
