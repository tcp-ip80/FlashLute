"""Access to the Lute v3 database.

Lute stores sentences in the `sentences` table already tokenized by its own
parser: tokens are separated by U+200B (zero-width space), and every sentence
also starts and ends with a U+200B. Spaces and punctuation are tokens of their
own, and paragraph breaks are the token '¶'. Multi-word terms in
`words.WoTextLC` follow the same convention.

This is why there is no need to import Lute's parser: its tokenization is
read straight from the database, for every language, including those that
need a dedicated parser (Japanese, Chinese, Thai, ...).
"""
import html
import sqlite3
import unicodedata

ZWS = '\u200b'
PARAGRAPH = '\u00b6'


def likeEscape(s):
    return s.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')


# Lute stores '*' in SeTextLC when SQLite's LOWER() (ASCII only) gives the
# same result as the parser: in that case the lowercase text must be derived
# from SeText. NULL happens for languages whose parser is not available.
SQL_TEXT_LC = "CASE WHEN SeTextLC IS NULL OR SeTextLC = '*' THEN SeText ELSE SeTextLC END"


def lowercaseOf(seText, seTextLc):
    if seTextLc is None or seTextLc == '*':
        return (seText or '').lower()
    return seTextLc


def visibleTokenCount(seText):
    """Number of tokens, excluding spaces, empty tokens and '¶'."""
    return sum(1 for t in (seText or '').split(ZWS) if t.strip() and t != PARAGRAPH)


def renderSentence(seText, seTextLc, woTextLc, wrap):
    """Return the sentence as HTML, with every occurrence of the term
    replaced by wrap(already_escaped_term)."""
    seText = seText or ''
    tokens = seText.split(ZWS)
    tokensLc = lowercaseOf(seText, seTextLc).split(ZWS)
    if len(tokens) != len(tokensLc):  # should not happen
        tokensLc = [t.lower() for t in tokens]
    term = woTextLc.split(ZWS)
    n = len(term)
    out, i = [], 0
    while i < len(tokens):
        if tokensLc[i:i + n] == term:
            out.append(wrap(html.escape(''.join(tokens[i:i + n]))))
            i += n
        else:
            if tokens[i] != PARAGRAPH:
                out.append(html.escape(tokens[i]))
            i += 1
    return ''.join(out)


def sentenceSeparator(previous, following):
    """What to put between two consecutive sentences. Lute strips the spaces
    at the ends of each sentence, so they have to be put back, except in
    scripts written without them (Chinese, Japanese: full-width characters)."""
    if not previous or not following or previous[-1].isspace() or following[0].isspace():
        return ''
    if any(unicodedata.east_asian_width(c) in 'WF' for c in (previous[-1], following[0])):
        return ''
    return ' '


class LuteDb:
    def __init__(self, luteDbPath):
        # timeout: Lute is usually open on the same file
        self.db = sqlite3.connect(luteDbPath, timeout=10)
        # Same as Lute does on its own connections: without recursive_triggers
        # the trigger that propagates status between parent and child terms
        # stops at the first level (sibling terms keep the old status).
        self.db.execute("PRAGMA recursive_triggers = ON")
        self.db.execute("PRAGMA foreign_keys = ON")

    def checkWritable(self):
        """Raise sqlite3.OperationalError if the database can't be changed: the
        file or its folder may be read-only. The test table is never saved."""
        try:
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute("CREATE TABLE flashlute_test (x)")
        finally:
            self.db.rollback()

    def isSupported(self):
        """sentences.SeTextLC was added in Lute 3.7.0 (December 2024)."""
        return any(column[1] == 'SeTextLC'
                   for column in self.db.execute("PRAGMA table_info(sentences)").fetchall())

    def loadLanguagesInfo(self):
        return self.db.execute("""SELECT LgID, LgName FROM words
            JOIN languages ON words.WoLgID = languages.LgID
            WHERE WoStatus NOT IN (0, 98)
            GROUP BY LgID ORDER BY count(*) DESC""").fetchall()

    def findSentenceIds(self, woTextLc, languageId, spoilersAllowed):
        pattern = '%' + ZWS + likeEscape(woTextLc) + ZWS + '%'
        # CROSS JOIN: SQLite must scan the sentences first and only once. Some
        # versions, left to choose, scan them again for every book.
        sql = """SELECT SeID FROM sentences
                 CROSS JOIN texts ON SeTxID = TxID
                 CROSS JOIN books ON TxBkID = BkID
                 WHERE BkLgID = ? AND SeText IS NOT NULL
                 AND """ + SQL_TEXT_LC + """ LIKE ? ESCAPE '\\'"""
        if not spoilersAllowed:
            sql += " AND TxReadDate IS NOT NULL"
        return [r[0] for r in self.db.execute(sql, (languageId, pattern))]

    def getSentenceWithContext(self, seId, minTokens, maxExtra=4):
        """Return a list of (SeText, SeTextLC): the requested sentence, plus
        whole neighbouring sentences until minTokens tokens are reached."""
        row = self.db.execute(
            "SELECT SeTxID, SeOrder, SeText, SeTextLC FROM sentences WHERE SeID=?",
            (seId,)).fetchone()
        if row is None or row[2] is None:
            return []
        txId, seOrder, seText, seTextLc = row
        group = [(seText, seTextLc)]
        count = visibleTokenCount(seText)
        if count >= minTokens:
            return group
        neighbours = {o: (t, lc) for o, t, lc in self.db.execute(
            """SELECT SeOrder, SeText, SeTextLC FROM sentences
               WHERE SeTxID = ? AND SeOrder BETWEEN ? AND ? AND SeOrder != ?""",
            (txId, seOrder - maxExtra, seOrder + maxExtra, seOrder))}
        for d in range(1, maxExtra + 1):
            for order, before in ((seOrder - d, True), (seOrder + d, False)):
                if count >= minTokens:
                    return group
                s = neighbours.get(order)
                if s is None or s[0] is None:
                    continue
                if before:
                    group.insert(0, s)
                else:
                    group.append(s)
                count += visibleTokenCount(s[0])
        return group

    def readSentencesSince(self, since):
        """(LgID, lowercase sentence) for every sentence of the pages
        marked as read after `since`."""
        rows = self.db.execute("""SELECT BkLgID, SeText, SeTextLC FROM sentences
            JOIN texts ON SeTxID = TxID
            JOIN books ON TxBkID = BkID
            WHERE TxReadDate > ? AND SeText IS NOT NULL""", (since,)).fetchall()
        return [(lg, lowercaseOf(t, lc)) for lg, t, lc in rows]
