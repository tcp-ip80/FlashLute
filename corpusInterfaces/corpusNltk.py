"""Example sentences from the corpora distributed with NLTK (www.nltk.org).

It needs the nltk package in Anki's Python and at least one of the corpora
below, for example: python -m nltk.downloader europarl_raw gutenberg
Without them it offers no languages, and nothing happens.
"""
import importlib
import importlib.util
import random
import re
import sys

from . import CorpusInterface, cutAround, findWord

# (language, module of nltk, corpus, files: regular expression)
SOURCES = [
    ('en', 'nltk.corpus', 'gutenberg', '.*'),
    ('en', 'nltk.corpus', 'inaugural', '.*'),
    ('en', 'nltk.corpus', 'state_union', '.*'),
    ('en', 'nltk.corpus', 'abc', '.*'),
    ('en', 'nltk.corpus', 'webtext', '.*'),
    ('pt', 'nltk.corpus', 'machado', r'.*\.txt'),
    ('de', 'nltk.corpus', 'genesis', 'german.*'),
    ('fi', 'nltk.corpus', 'genesis', 'finnish.*'),
    ('fr', 'nltk.corpus', 'genesis', 'french.*'),
    ('pt', 'nltk.corpus', 'genesis', 'portuguese.*'),
    ('sv', 'nltk.corpus', 'genesis', 'swedish.*'),
] + [
    (code, 'nltk.corpus.europarl_raw', name, '.*') for code, name in (
        ('da', 'danish'), ('de', 'german'), ('el', 'greek'), ('en', 'english'),
        ('es', 'spanish'), ('fi', 'finnish'), ('fr', 'french'), ('it', 'italian'),
        ('nl', 'dutch'), ('pt', 'portuguese'), ('sv', 'swedish'))
]


notes = []  # why some corpora are missing: written in user_files/corpora.log


def prepareText(language, text):
    """One paragraph per line, without the spaces that some corpora put
    around punctuation."""
    paragraphs = re.split(r'\n\s*\n', text)
    paragraphs = (' '.join(p.split()) for p in paragraphs)
    text = '\n'.join(p for p in paragraphs if p)
    text = re.sub(r' ([.,;:!?)\]»”…])', r'\1', text)
    if language in ('it', 'fr'):  # un ' epoca
        text = re.sub(r"(?<=\w) ?' ?(?=\w)", "'", text)
    text = re.sub(r'([(\[«“¿¡]) ', r'\1', text)
    return re.sub(r'" ([^"\n]{1,300}?) "', r'"\1"', text)


class NltkCorpus(CorpusInterface):
    """One of NLTK's corpora."""

    def __init__(self, LuteTokenizer, name, sources):
        super().__init__(LuteTokenizer)
        self.name = name        # shown after each sentence
        self.sources = sources  # {language: [(corpus reader, file)]}
        self.texts = {}         # {language: [(text, lowercase text)]}

    def availableLanguages(self):
        return list(self.sources)

    def loadTexts(self, language):
        if language not in self.texts:
            self.texts[language] = []
            for corpus, file in self.sources[language]:
                text = prepareText(language, corpus.raw(file))
                lowered = self.lowercase(language, text)
                if len(lowered) != len(text):  # positions must match
                    text = lowered
                self.texts[language].append((text, lowered))
        return self.texts[language]

    def findExampleSentences(self, language, word, limit=3, sentenceLength=21):
        texts = list(self.loadTexts(language))
        random.shuffle(texts)
        sentences, used = [], set()
        # if possible, every sentence from a different text
        for _ in range(limit):
            for n, (text, lowered) in enumerate(texts):
                if len(sentences) == limit:
                    return sentences
                position = self.randomOccurrence(lowered, word)
                if position is None or (n, position) in used:
                    continue
                used.add((n, position))
                sentence = self.sentenceAt(language, text, position, word, sentenceLength)
                if sentence is None:
                    continue
                sentence = self.withSource(sentence, self.name)
                if sentence not in sentences:
                    sentences.append(sentence)
        return sentences

    @staticmethod
    def randomOccurrence(text, word):
        """Position of an occurrence of the word, the first one after a random
        point; None if there are none."""
        def search(start, end):
            while True:
                p = text.find(word, start, end)
                if p < 0:
                    return None
                after = p + len(word)
                if not text[p - 1:p].isalnum() and not text[after:after + 1].isalnum():
                    return p
                start = p + 1
        middle = random.randrange(len(text) + 1)
        p = search(middle, len(text))
        return p if p is not None else search(0, min(middle + len(word), len(text)))

    def sentenceAt(self, language, text, position, word, sentenceLength):
        """Tokenize only the surroundings of the word."""
        margin = 15 * sentenceLength
        paragraphStart = text.rfind('\n', 0, position) + 1
        paragraphEnd = text.find('\n', position)
        paragraphEnd = len(text) if paragraphEnd < 0 else paragraphEnd
        start = max(paragraphStart, position - margin)
        if start > paragraphStart:  # don't start in the middle of a word
            start = max(text.rfind(' ', paragraphStart, start), paragraphStart)
        end = min(paragraphEnd, position + len(word) + margin)
        if end < paragraphEnd:
            end = text.find(' ', end, paragraphEnd)
            end = paragraphEnd if end < 0 else end
        before = self.tokenize(language, text[start:position])
        tokens = before + self.tokenize(language, text[position:end])
        lowered = [self.lowercase(language, t) for t in tokens]
        for first, last in findWord(lowered, word):
            if first >= len(before):
                return cutAround(tokens, first, last, sentenceLength)
        return None


def createInterfaces(LuteTokenizer):
    """One interface for each corpus that has been downloaded."""
    if importlib.util.find_spec('nltk') is None:
        notes.append(f'nltk is not installed in {sys.prefix}')
        return []
    corpora = {}  # {name: {language: [(corpus reader, file)]}}
    for language, module, name, files in SOURCES:
        try:
            reader = getattr(importlib.import_module(module), name)
            found = [(reader, f) for f in reader.fileids() if re.fullmatch(files, f)]
        except LookupError as e:  # corpus not downloaded, or refused by nltk
            if 'Refused' in str(e):
                notes.append(f'{name} ({language}) refused by nltk, because other users can '
                             'change the files: try chmod -R go-w ~/nltk_data')
            else:
                notes.append(f'{name} ({language}) not found')
            continue
        # Europarl has a reader for each language, but it is one corpus
        shown = 'europarl' if module.endswith('europarl_raw') else name
        if found:
            corpora.setdefault(shown, {}).setdefault(language, []).extend(found)
    return [NltkCorpus(LuteTokenizer, name, sources) for name, sources in corpora.items()]
