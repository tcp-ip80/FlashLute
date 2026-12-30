"""Example sentences from external corpora (for users who can write code).

They are used only when Lute's database has too few examples of a word. The
rest of FlashLute knows nothing about this package except ExternalCorpora.

To add your own corpus, write a module called corpusSOMETHING.py containing a
subclass of CorpusInterface, and put it either

- in this folder, or
- in user_files/corpusInterfaces, inside the add-on folder (create it if it is
  missing). This is the better place: AnkiWeb deletes everything else when it
  updates the add-on.

In both cases the module starts with:

    from . import CorpusInterface

If a module needs Python packages that Anki doesn't have, such as nltk, install
them in user_files/pythonPackages, with the same version of Python as Anki:

    python -m pip install --target .../user_files/pythonPackages nltk

A module that gives access to several corpora can define a function
createInterfaces(LuteTokenizer) that returns a list of CorpusInterface objects,
one per corpus (see corpusNltk.py). Without it, every subclass of
CorpusInterface in the module is used.

The corpora are asked in random order and, if possible, every sentence comes
from a different one. Restart Anki after changing a module. If one fails, cards
still work: the error is printed and saved in user_files/corpusErrors.log. The
corpora found are listed in user_files/corpora.log.
"""
import importlib
import os
import pkgutil
import random
import re
import sys
import traceback

from .languageCodes import LANGUAGE_CODES
from .luteTokenizer import createTokenizer

ZWS = '\u200b'
PARAGRAPH = '\u00b6'
USER_FILES = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'user_files')

# Modules in the user's folder become part of this package
__path__.append(os.path.join(USER_FILES, 'corpusInterfaces'))


class CorpusInterface:
    """Base class for the interfaces to external corpora."""

    def __init__(self, LuteTokenizer):
        """LuteTokenizer(language) returns a tokenizer that splits words as
        Lute does, or None if there isn't one for that language.
        Its methods are:

            tokenize(text, onlyWords=True)  -> list of strings
            lowercase(text)                 -> string

        With onlyWords=False, spaces and punctuation are included, and
        paragraph breaks are the token '¶'."""
        self.LuteTokenizer = LuteTokenizer

    def availableLanguages(self):
        """The languages this corpus has sentences for, e.g. ['en', 'it'].
        Use ISO 639 codes (see languageCodes.py) or, for a language without
        a code, the name it has in Lute."""
        raise NotImplementedError

    def findExampleSentences(self, language, word, limit=3, sentenceLength=21):
        """Return at most `limit` sentences containing `word`. Each sentence
        is a list of tokens, spaces and punctuation included, and ends with
        the name of the corpus: see withSource().

        language: one of the values returned by availableLanguages().
        word: in lowercase. It can be an expression, such as 'at once'."""
        raise NotImplementedError

    # ---------------------------------------- helpers, use them if you like

    def tokenize(self, language, text):
        """Tokens of the text, spaces and punctuation included: split as Lute
        does if possible, otherwise in a simple way."""
        tokenizer = self.LuteTokenizer(language)
        if tokenizer is not None:
            return tokenizer.tokenize(text, onlyWords=False)
        return re.findall(r'\w+|\W+', text)

    def lowercase(self, language, text):
        tokenizer = self.LuteTokenizer(language)
        return tokenizer.lowercase(text) if tokenizer is not None else text.lower()

    @staticmethod
    def withSource(sentence, corpusName):
        """Add the name of the corpus at the end of a sentence: '(europarl)'.
        It is a single token, so it can't be mistaken for the word."""
        return sentence + [f' ({corpusName})']

    def sentencesWithWord(self, language, tokens, word, sentenceLength=21):
        """Every occurrence of the word in a text, with the words around it:
        a list of token lists, each with about sentenceLength words."""
        lowered = [self.lowercase(language, t) for t in tokens]
        return [cutAround(tokens, start, end, sentenceLength)
                for start, end in findWord(lowered, word)]


def findWord(lowercaseTokens, word):
    """Yield (start, end) for every run of tokens that together form the word."""
    start = 0
    while start < len(lowercaseTokens):
        end, joined = start, ''
        while end < len(lowercaseTokens) and len(joined) < len(word):
            joined += lowercaseTokens[end]
            end += 1
        if joined and joined == word:
            yield start, end
            start = end
        else:
            start += 1


def cutAround(tokens, start, end, sentenceLength):
    """The tokens from start to end with half of sentenceLength words on each
    side, without leaving the paragraph; '…' marks where the text was cut."""
    def isWord(token):
        return any(c.isalnum() for c in token)

    first, words = start, 0
    while first > 0 and tokens[first - 1] != PARAGRAPH and words < sentenceLength // 2:
        first -= 1
        words += isWord(tokens[first])
    last, words = end, 0
    while last < len(tokens) and tokens[last] != PARAGRAPH and words < sentenceLength // 2:
        words += isWord(tokens[last])
        last += 1
    result = list(tokens[first:last])
    if first > 0 and tokens[first - 1] != PARAGRAPH:
        result.insert(0, '…')
    if last < len(tokens) and tokens[last] != PARAGRAPH and any(isWord(t) for t in tokens[last:]):
        result.append('…')
    return result


def toLuteFormat(tokens, woTextLc, lowercase):
    """Convert a list of tokens into (SeText, SeTextLC), as Lute stores a
    sentence. None if it doesn't contain the term: the card would have no gap."""
    tokens = [re.sub(r'\s+', ' ', str(t).replace(ZWS, '').replace(PARAGRAPH, ' ')) for t in tokens]
    lowered = [lowercase(t) for t in tokens]
    termTokens = woTextLc.split(ZWS)
    text, textLc, position = [], [], 0
    for start, end in findWord(lowered, ''.join(termTokens)):
        text += tokens[position:start]
        textLc += lowered[position:start]
        # split the term as Lute does, even if the corpus splits it differently
        original, offset = ''.join(tokens[start:end]), 0
        for t in termTokens:
            text.append(original[offset:offset + len(t)])
            offset += len(t)
        text[-1] += original[offset:]
        textLc += termTokens
        position = end
    if position == 0:
        return None
    text += tokens[position:]
    textLc += lowered[position:]
    return ZWS + ZWS.join(text) + ZWS, ZWS + ZWS.join(textLc) + ZWS


def writeLog(name, text, mode='w'):
    try:
        os.makedirs(USER_FILES, exist_ok=True)
        with open(os.path.join(USER_FILES, name), mode, encoding='utf-8') as f:
            f.write(text + '\n')
    except OSError:
        pass


reportedErrors = set()


def reportError(source):
    """Save an error, once, without deleting the others since Anki started."""
    message = f'FlashLute, error in {source}:\n{traceback.format_exc()}'
    if message in reportedErrors:
        return
    print(message)
    writeLog('corpusErrors.log', message, 'a' if reportedErrors else 'w')
    reportedErrors.add(message)


class ExternalCorpora:
    """What the rest of the add-on uses. Nothing is loaded until the first
    time Lute has too few examples."""

    def __init__(self, luteDb, luteSourcePath=None):
        """luteDb: connection to Lute's database. luteSourcePath: folder that
        contains the `lute` package, if Anki's Python can't import it."""
        self.db = luteDb
        self.luteSourcePath = luteSourcePath
        self.interfaces = None  # [(CorpusInterface, set of languages)]
        self.tokenizers = {}    # {LgID: tokenizer or None}
        self.currentLanguage = None  # LgID

    def loadInterfaces(self):
        self.interfaces = []
        log = [f'Python {sys.version.split()[0]} in {sys.prefix}']
        packages = os.path.join(USER_FILES, 'pythonPackages')
        if os.path.isdir(packages) and packages not in sys.path:
            sys.path.append(packages)  # last: Anki's own packages come first
        names = {m.name for m in pkgutil.iter_modules(__path__) if m.name.startswith('corpus')}
        for name in sorted(names):
            try:
                module = importlib.import_module(f'{__name__}.{name}')
                if hasattr(module, 'createInterfaces'):
                    interfaces = module.createInterfaces(self.LuteTokenizer)
                else:
                    interfaces = [c(self.LuteTokenizer) for c in list(vars(module).values())
                                  if isinstance(c, type) and issubclass(c, CorpusInterface)
                                  and c.__module__ == module.__name__]
                found = [(i, set(i.availableLanguages())) for i in interfaces]
                self.interfaces += found
                log += [f"{name}: {getattr(i, 'name', type(i).__name__)} ({', '.join(sorted(languages))})"
                        for i, languages in found] or [f'{name}: no corpora']
                log += [f'{name}: {note}' for note in getattr(module, 'notes', ())]
            except Exception:
                reportError(name)
                log.append(f'{name}: error, see corpusErrors.log')
        writeLog('corpora.log', '\n'.join(log))

    def languageNames(self, languageId):
        """How a corpus may call the language: ISO code, name in Lute."""
        row = self.db.execute("SELECT LgName FROM languages WHERE LgID=?", (languageId,)).fetchone()
        if row is None:
            return []
        code = LANGUAGE_CODES.get(row[0].strip().lower())
        return [code, row[0]] if code else [row[0]]

    def LuteTokenizer(self, language):
        languageId = self.currentLanguage
        if languageId is None or language not in self.languageNames(languageId):
            languageId = next((lgId for lgId, in self.db.execute("SELECT LgID FROM languages").fetchall()
                               if language in self.languageNames(lgId)), None)
        if languageId is None:
            return None
        return self.tokenizerFor(languageId)

    def tokenizerFor(self, languageId):
        if languageId not in self.tokenizers:
            self.tokenizers[languageId] = createTokenizer(self.db, languageId, self.luteSourcePath)
        return self.tokenizers[languageId]

    def findExampleSentences(self, languageId, woTextLc, limit):
        """A list of at most `limit` (SeText, SeTextLC). Never raises."""
        found = []
        try:
            if self.interfaces is None:
                self.loadInterfaces()
            self.currentLanguage = languageId
            names = self.languageNames(languageId)
            interfaces = [(i, next(n for n in names if n in languages))
                          for i, languages in self.interfaces if languages.intersection(names)]
            if not interfaces:
                return found
            tokenizer = self.tokenizerFor(languageId)
            lowercase = tokenizer.lowercase if tokenizer is not None else str.lower
        except Exception:
            reportError('corpusInterfaces')
            return found

        def ask(interface, language, n):
            """At most n new sentences from a corpus."""
            sentences = []
            try:
                for tokens in interface.findExampleSentences(language, woTextLc.replace(ZWS, ''), n):
                    sentence = toLuteFormat(tokens, woTextLc, lowercase)
                    if sentence is not None and sentence not in found + sentences:
                        sentences.append(sentence)
            except Exception:
                reportError(type(interface).__module__)
            return sentences[:n]

        random.shuffle(interfaces)
        # one sentence from each corpus...
        useful = []
        for interface, language in interfaces:
            if len(found) >= limit:
                return found
            sentences = ask(interface, language, 1)
            if sentences:
                found += sentences
                useful.append((interface, language))
        # ...then, if they are not enough, more from those that have the word
        if len(found) < limit:
            more = [ask(interface, language, limit) for interface, language in useful]
            for turn in range(limit):
                for sentences in more:
                    if turn < len(sentences) and len(found) < limit:
                        found.append(sentences[turn])
        return found
