'''Foreign names and surnames which neither dictionary knows, so LanguageTool reports them as typos
("Politecnico di Torino", "Khatiba").'''
import re

# "do", "y" and "la" are left out: "do" is a Polish preposition ("z Gdańska do Warszawy")
PARTICLES = {"di", "da", "de", "del", "della", "du", "des", "von", "van", "der", "den", "dos", "das"}
# Polish endings of a declined surname, also written after an apostrophe ("Joyce'a")
CASE_ENDINGS = {"a", "u", "y", "i", "ę", "ą", "o", "e", "ie", "em", "iem", "om", "owi", "owie", "ów",
                "ego", "iego", "emu", "iemu", "im", "ym", "ami", "ach"}
# endings which replace the final "a" of a surname ("Zaharia" -> "Zaharii", "Kuroda" -> "Kurody")
ENDINGS_INSTEAD_OF_A = {"y", "i", "ę", "ą", "o", "ie"}
MIN_SURNAME_LENGTH = 3

_WORD = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*")


def bibliography_surnames(blocks):
    '''Every capitalized word of the bibliography, lowercased: the authors, also those the model did not recognize.'''
    return {word.lower()
            for block in blocks if getattr(block.block, "is_bibliography", False)
            for word in _WORD.findall(block.contents)
            if len(word) >= MIN_SURNAME_LENGTH and word[0].isupper()}


def is_bibliography_surname(word, surnames):
    '''Checks if the word is a surname from the bibliography, in the basic or in a declined form.'''
    if not word[:1].isupper():
        return False
    word = word.lower()
    if word in surnames:
        return True
    apostrophe = re.fullmatch(r"(.+)['’](\w+)", word)
    if apostrophe:
        return apostrophe.group(1) in surnames and apostrophe.group(2) in CASE_ENDINGS
    for cut in range(MIN_SURNAME_LENGTH, len(word)):
        stem, ending = word[:cut], word[cut:]
        if ending in CASE_ENDINGS and stem in surnames:
            return True
        if ending in ENDINGS_INSTEAD_OF_A and stem + "a" in surnames:
            return True
    return False


# one word in a parenthesis, or the first of several: "(UnB)", "(PoliTo, 2019)"
_IN_PARENTHESIS = re.compile(r"\(\s*([^\W\d_]{2,10})\s*[),;]")


def _spells(abbreviation, name_words):
    '''Checks if the capitals of the abbreviation are, in order, first letters of capitalized words of the name.'''
    initials = iter(word[0] for word in name_words if word[0].isupper())
    return all(letter in initials for letter in abbreviation if letter.isupper())


def introduced_abbreviations(blocks):
    '''Abbreviations with small letters, written in a parenthesis after the name they shorten: "Universidade de
    Brasília (UnB)", "Politecnico di Torino (PoliTo)". The capitals must match the name, so a misspelled word in
    a parenthesis is still reported.'''
    abbreviations = set()
    for block in blocks:
        for found in _IN_PARENTHESIS.finditer(block.contents):
            word = found.group(1)
            if sum(letter.isupper() for letter in word) < 2 or word.isupper():
                continue
            # the name starts at the punctuation before it, the previous item of a list is not a part of it
            name = re.split(r"[.,;:()]", block.contents[:found.start()])[-1]
            if _spells(word, _WORD.findall(name)):
                abbreviations.add(word)
    return abbreviations


def is_name_with_particle(text, offset, length):
    '''Checks if the finding is a part of a name like "Politecnico di Torino" or "Ludwig van Beethoven":
    a capitalized word, a particle (or two, "van der") and a capitalized word, only spaces between them.'''
    words = list(_WORD.finditer(text))
    for i, word in enumerate(words):
        if word.group() not in PARTICLES:
            continue
        first, last = i, i
        while first > 0 and words[first - 1].group() in PARTICLES:
            first -= 1
        while last + 1 < len(words) and words[last + 1].group() in PARTICLES:
            last += 1
        if first == 0 or last + 1 == len(words):
            continue
        name = words[first - 1:last + 2]
        if not (name[0].group()[0].isupper() and name[-1].group()[0].isupper()):
            continue
        if any(text[a.end():b.start()].strip() for a, b in zip(name, name[1:])):
            continue
        if name[0].start() <= offset and offset + length <= name[-1].end():
            return True
    return False
