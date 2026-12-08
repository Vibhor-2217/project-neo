"""Mending a first name the speech recogniser spelled as something else ("prea" for Priya, "deepack" for Deepak).

Whisper writes a name it has never seen as the nearest English-looking sound. People's names are the one thing NEO stores and then
looks up, so a wrong spelling at the moment of saving makes the lookup fail later. This is deliberately narrow: it only runs on the
word that ends a sentence after "is", "about", "named", "call", "for" or "to", only when that word is not already a known name,
and only when it begins with the same letter and sounds very close to exactly one known name.
"""

import difflib
import re

COMMON_NAMES = """
aarav aarti aashish abhay abhishek aditi aditya ajay akash akhil alok aman amit amita amrita anand ananya anil anita anjali ankit ankita
anna anuj anurag anushka arjun arun aryan asha ashok ashwin ayush bhavna chetan deepa deepak dev devika dhruv divya gaurav geeta gopal
hari harsh harshita hemant ila indra isha ishaan jaya jyoti kabir kajal kamal karan karthik kavita kiran kishore komal krishna kunal
lakshmi lalit lata madhav mahesh manish manoj mansi mayank meera meena mohan mohit mukesh nandini naveen neha nidhi nikhil nisha
nitin om pallavi pankaj parth pooja prabhat pradeep prakash pranav prashant pratik preeti priya priyanka puneet rahul raj rajat
rajesh rakesh ramesh rashmi ravi rekha rohan rohit sachin sagar sahil sakshi sameer sandeep sanjay sanjana sara saurabh shalini
shikha shiv shreya shruti shubham siddharth simran sneha sonia sonu suhani sunil suresh sushma swati tanvi tarun tushar uday
varun vikas vikram vinay vinod vishal vivek yash yogesh zoya
adam alex alice amy andrew anna ben beth bob brian carol chris claire daniel dave david diana ed emma eric frank gary george grace
hannah harry helen henry jack james jane jason jenny jessica john jon julia karen kate kevin laura linda lisa lucy mark martin mary
matt megan mike nancy neil nick olivia paul peter rachel richard robert sam sarah scott simon sophie steve susan tim tom tony zach
""".split()
_NAMES = set(COMMON_NAMES)

# Words that can end a sentence after those cue words and must never be turned into a name.
_NEVER = {"time", "tomorrow", "today", "tonight", "later", "now", "again", "this", "that", "them", "there", "here", "work", "home", "lunch",
          "dinner", "milk", "bread", "sleep", "bed", "night", "morning", "noon", "music", "mail", "email", "note", "notes"}

_PEOPLE_CUE = re.compile(r"\b(?:manager|boss|wife|husband|partner|sister|brother|friend|mother|father|mom|dad|colleague|teammate|mentor|"
                         r"recruiter|doctor|forget|remember|call|text|message|meeting|meet|tell|ask|named)\b", re.I)
_TAIL = re.compile(r"\b(is|about|named|call|for|to)\s+([A-Za-z][A-Za-z'-]{2,11})(?=[.!?]*$)")


def snap_name(word: str) -> str:
    """The known first name this word was probably meant to be, or the word itself."""
    low = word.lower()
    if low in _NAMES or low in _NEVER or len(low) < 3:
        return word
    close = [n for n in difflib.get_close_matches(low, _NAMES, n=3, cutoff=0.78) if n[0] == low[0] and abs(len(n) - len(low)) <= 2]
    if close:
        return close[0].capitalize()
    # same consonants in the same order ("prea" and "priya" are both p-r) and still fairly alike in spelling
    same_sound = [n for n in _NAMES if n[0] == low[0] and _skeleton(n) == _skeleton(low) and len(_skeleton(low)) >= 2
                  and difflib.SequenceMatcher(None, low, n).ratio() >= 0.6]
    return same_sound[0].capitalize() if len(same_sound) == 1 else word


def _skeleton(word: str) -> str:
    """The consonants of a word, doubles squeezed: priya -> pr, deepak -> dpk."""
    return re.sub(r"(.)\1+", r"\1", word[0] + re.sub(r"[aeiouyh]", "", word[1:]))


def mend_final_name(sentence: str) -> str:
    """Apply `snap_name` to the last word of a sentence when it follows is / about / named / call / for / to."""
    found = _TAIL.search(sentence)
    if not found or not _PEOPLE_CUE.search(sentence):          # "I applied to Amazon" is a company, not a person
        return sentence
    word = found.group(2)
    joined = word.replace("-", "").replace("'", "")                # "pre-a" is "prea"
    fixed = snap_name(joined)
    if fixed == joined:                                            # nothing known to snap to: leave the sentence as it was
        return sentence
    return sentence[:found.start(2)] + fixed + sentence[found.end(2):]
