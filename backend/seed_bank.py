"""
COGNIQ - Question Bank seed data

Real, exam-quality content across six core CS topics, not placeholder
questions. Each MCQ has plausible distractors (not obviously-wrong padding),
each subjective question carries multiple genuinely different acceptable
phrasings (which is what the semantic matcher is actually for - see
semantic_match.py), and each coding question has several test cases
including at least one edge case.

Run standalone with `python seed_bank.py`, or it's called automatically from
seed.py. Idempotent: matches on (topic, prompt) so re-running never creates
duplicates.
"""
import json
from database import SessionLocal, engine, Base
import models

Base.metadata.create_all(bind=engine)
db = SessionLocal()


def add(topic, difficulty, qtype, prompt, marks, **kwargs):
    exists = db.query(models.QuestionBankItem).filter(
        models.QuestionBankItem.topic == topic,
        models.QuestionBankItem.prompt == prompt,
    ).first()
    if exists:
        return
    db.add(models.QuestionBankItem(
        topic=topic, difficulty=difficulty, type=qtype, prompt=prompt,
        suggested_marks=marks,
        options_json=json.dumps(kwargs.get("options", [])),
        correct_option_index=kwargs.get("correct_option_index"),
        reference_answers_json=json.dumps(kwargs.get("reference_answers", [])),
        starter_code=kwargs.get("starter_code", ""),
        language=kwargs.get("language", "python"),
        test_cases_json=json.dumps(kwargs.get("test_cases", [])),
        is_public=True,
    ))


# =====================================================================
# TOPIC 1 — Data Structures & Algorithms
# =====================================================================
T = "Data Structures & Algorithms"

add(T, "easy", "mcq",
    "Which data structure provides O(1) average-case lookup by key?",
    2, options=["Array", "Linked list", "Hash table", "Balanced binary search tree"],
    correct_option_index=2)

add(T, "easy", "mcq",
    "A stack processes elements in which order?",
    2, options=["First-In-First-Out (FIFO)", "Last-In-First-Out (LIFO)",
                "Priority order", "Random order"],
    correct_option_index=1)

add(T, "medium", "mcq",
    "What is the worst-case time complexity of searching an unbalanced binary search tree "
    "that has degenerated into a linked list?",
    3, options=["O(1)", "O(log n)", "O(n)", "O(n log n)"],
    correct_option_index=2)

add(T, "medium", "subjective",
    "Explain the key differences between an array and a linked list, including at least "
    "one situation where each is the better choice.",
    5, reference_answers=[
        "An array stores elements in contiguous memory with O(1) index access but costly "
        "insertion or deletion in the middle, while a linked list stores elements as nodes "
        "connected by pointers, giving O(1) insertion/deletion at a known position but only "
        "O(n) access by index. Arrays are better when random access is frequent; linked lists "
        "are better when frequent insertion or deletion happens away from the ends.",
        "Arrays allocate a fixed contiguous block of memory so any element can be reached "
        "directly using its index, but resizing or shifting elements is expensive. Linked "
        "lists use separately allocated nodes linked by pointers, so adding or removing a "
        "node only requires updating a few pointers, at the cost of losing direct indexed access.",
    ])

add(T, "hard", "subjective",
    "Explain why a self-balancing binary search tree (such as an AVL or Red-Black tree) "
    "guarantees better worst-case performance than a plain BST, and what the balancing "
    "operation is actually doing.",
    6, reference_answers=[
        "A plain BST's height depends on insertion order and can degrade to O(n) in the worst "
        "case if elements are inserted in sorted order, making it behave like a linked list. "
        "A self-balancing tree performs rotations after insertions or deletions to keep the "
        "height logarithmic in the number of nodes, which keeps search, insert, and delete at "
        "O(log n) regardless of insertion order.",
        "Balancing works by restructuring the tree - rotating subtrees - whenever an insertion "
        "or deletion makes one side too much taller than the other, so the height stays "
        "proportional to log(n) instead of growing linearly with skewed input.",
    ])

add(T, "easy", "coding",
    "Read an integer n, then n space-separated integers on the next line. Print them "
    "reversed, space-separated, on one line.",
    5, language="python",
    starter_code="n = int(input())\narr = list(map(int, input().split()))\n# your code here\n",
    test_cases=[
        {"input": "5\n1 2 3 4 5", "expected_output": "5 4 3 2 1"},
        {"input": "1\n7", "expected_output": "7"},
        {"input": "3\n-2 0 9", "expected_output": "9 0 -2"},
    ])

add(T, "easy", "coding",
    "Read a string and print YES if it is a palindrome (reads the same forwards and "
    "backwards, case-sensitive) and NO otherwise.",
    4, language="python",
    starter_code="s = input()\n# your code here\n",
    test_cases=[
        {"input": "madam", "expected_output": "YES"},
        {"input": "hello", "expected_output": "NO"},
        {"input": "a", "expected_output": "YES"},
        {"input": "Madam", "expected_output": "NO"},
    ])

add(T, "medium", "coding",
    "Read an integer n, then n space-separated integers. Print the two 0-indexed positions "
    "(space-separated, smaller index first) of the pair that sums to exactly 10. Assume "
    "exactly one such pair exists.",
    6, language="python",
    starter_code="n = int(input())\narr = list(map(int, input().split()))\n# your code here\n",
    test_cases=[
        {"input": "4\n2 8 3 7", "expected_output": "0 1"},
        {"input": "5\n1 9 4 6 0", "expected_output": "0 1"},
        {"input": "3\n5 5 20", "expected_output": "0 1"},
    ])

add(T, "medium", "coding",
    "Read a string containing only the characters ( ) { } [ ]. Print YES if the brackets "
    "are balanced and correctly nested, NO otherwise.",
    6, language="python",
    starter_code="s = input()\n# your code here\n",
    test_cases=[
        {"input": "({[]})", "expected_output": "YES"},
        {"input": "([)]", "expected_output": "NO"},
        {"input": "(((", "expected_output": "NO"},
        {"input": "()()()", "expected_output": "YES"},
    ])

add(T, "medium", "coding",
    "Read an integer n, then n space-separated integers (which may include duplicates). "
    "Print the second-largest DISTINCT value. It is guaranteed at least two distinct "
    "values exist.",
    6, language="python",
    starter_code="n = int(input())\narr = list(map(int, input().split()))\n# your code here\n",
    test_cases=[
        {"input": "5\n4 1 9 9 3", "expected_output": "4"},
        {"input": "3\n5 5 2", "expected_output": "2"},
        {"input": "4\n-1 -5 -2 -9", "expected_output": "-2"},
    ])


# =====================================================================
# TOPIC 2 — Object-Oriented Programming
# =====================================================================
T = "Object-Oriented Programming"

add(T, "easy", "mcq",
    "Which OOP principle allows a subclass to provide its own implementation of a method "
    "already defined in its parent class?",
    2, options=["Encapsulation", "Abstraction", "Polymorphism (method overriding)", "Composition"],
    correct_option_index=2)

add(T, "easy", "mcq",
    "Which access modifier restricts a member's visibility to only within the same class?",
    2, options=["public", "protected", "private", "static"],
    correct_option_index=2)

add(T, "medium", "mcq",
    "What best describes the relationship in 'a Car has an Engine' when the Engine object "
    "is a field inside the Car class?",
    3, options=["Inheritance", "Composition", "Polymorphism", "Interface implementation"],
    correct_option_index=1)

add(T, "medium", "subjective",
    "Explain encapsulation and why it matters, with a concrete example.",
    5, reference_answers=[
        "Encapsulation means bundling an object's data together with the methods that operate "
        "on it, and restricting direct access to that data from outside the class - typically "
        "by making fields private and exposing controlled access through public getter and "
        "setter methods. For example, a BankAccount class might keep its balance field private "
        "and only allow it to change through a withdraw() method that checks for sufficient "
        "funds, preventing the balance from ever being set to an invalid value directly.",
        "It's the practice of hiding an object's internal state and only allowing it to be "
        "modified through a well-defined public interface, which protects the object's "
        "invariants - for instance, a Temperature class might only allow setting the value in "
        "Celsius through a method that validates it isn't below absolute zero.",
    ])

add(T, "medium", "subjective",
    "Explain the difference between method overloading and method overriding.",
    5, reference_answers=[
        "Overloading is defining multiple methods with the same name but different parameter "
        "lists within the same class, resolved at compile time based on the arguments passed. "
        "Overriding is when a subclass redefines a method that already exists in its parent "
        "class with the same signature, resolved at runtime based on the actual object type - "
        "this is what enables polymorphism.",
        "Overloading happens within one class and is about having several versions of a method "
        "that differ in their parameters. Overriding happens across a parent-child class "
        "relationship and replaces the parent's implementation with the child's version, "
        "decided at runtime rather than compile time.",
    ])

add(T, "medium", "coding",
    "A simple bank account starts with a given balance. Read the starting balance, then an "
    "integer n, then n transactions (positive for deposit, negative for withdrawal) one per "
    "line. If a withdrawal would make the balance negative, skip it. Print the final balance.",
    7, language="python",
    starter_code="balance = float(input())\nn = int(input())\n# your code here\n",
    test_cases=[
        {"input": "100\n3\n50\n-30\n-200", "expected_output": "120.0"},
        {"input": "0\n2\n-10\n25", "expected_output": "25.0"},
        {"input": "500\n1\n-500", "expected_output": "0.0"},
    ])


# =====================================================================
# TOPIC 3 — Database Management Systems
# =====================================================================
T = "Database Management Systems"

add(T, "easy", "mcq",
    "Which SQL command permanently removes a table's structure along with all its data?",
    2, options=["DELETE", "TRUNCATE", "DROP", "REMOVE"],
    correct_option_index=2)

add(T, "medium", "mcq",
    "A table is in Third Normal Form (3NF) when, in addition to being in 2NF, it has no:",
    3, options=["Repeating groups", "Partial dependencies on a composite key",
                "Transitive dependencies on the primary key", "Foreign keys"],
    correct_option_index=2)

add(T, "easy", "mcq",
    "Which type of SQL join returns only the rows that have matching values in both tables?",
    2, options=["LEFT JOIN", "RIGHT JOIN", "INNER JOIN", "FULL OUTER JOIN"],
    correct_option_index=2)

add(T, "medium", "subjective",
    "Explain the difference between DELETE, TRUNCATE, and DROP in SQL.",
    5, reference_answers=[
        "DELETE removes rows matching a WHERE condition (or all rows if no condition is given) "
        "and can be rolled back since it's logged row by row; it keeps the table structure. "
        "TRUNCATE removes all rows at once, is faster since it doesn't log individual row "
        "deletions, and also keeps the table structure. DROP removes the entire table "
        "structure along with its data permanently.",
        "DELETE is a row-level operation that can filter which rows to remove and supports "
        "rollback. TRUNCATE clears an entire table quickly with minimal logging but can't "
        "filter rows. DROP goes further than both by deleting the table definition itself, "
        "not just its contents.",
    ])

add(T, "hard", "subjective",
    "Explain the ACID properties of a database transaction.",
    6, reference_answers=[
        "Atomicity means a transaction either completes entirely or has no effect at all - "
        "there's no partial execution. Consistency means a transaction takes the database from "
        "one valid state to another, respecting all constraints. Isolation means concurrent "
        "transactions don't interfere with each other's intermediate states. Durability means "
        "once a transaction commits, its changes survive even a system crash.",
        "ACID stands for Atomicity (all-or-nothing execution), Consistency (constraints and "
        "rules always hold before and after), Isolation (concurrent transactions behave as if "
        "run one at a time), and Durability (committed changes are permanently saved).",
    ])


# =====================================================================
# TOPIC 4 — Operating Systems
# =====================================================================
T = "Operating Systems"

add(T, "easy", "mcq",
    "Which of these CPU scheduling algorithms is non-preemptive?",
    2, options=["Round Robin", "First-Come-First-Served (FCFS)", "Preemptive Priority Scheduling",
                "Shortest Remaining Time First"],
    correct_option_index=1)

add(T, "medium", "mcq",
    "Which of the following is NOT one of the four necessary conditions for deadlock?",
    3, options=["Mutual exclusion", "Hold and wait", "Preemption",
                "Circular wait"],
    correct_option_index=2)

add(T, "medium", "subjective",
    "Explain the difference between a process and a thread.",
    5, reference_answers=[
        "A process is an independently executing program with its own private memory space, "
        "file handles, and system resources, isolated from other processes. A thread is a "
        "smaller unit of execution that lives inside a process and shares that process's "
        "memory and resources with other threads in the same process, making thread creation "
        "and context switching cheaper than process creation.",
        "Processes are isolated from each other and communicate only through explicit "
        "inter-process communication, while threads within the same process share memory "
        "directly, which makes them faster to create and communicate between but also means "
        "they must be synchronized carefully to avoid race conditions.",
    ])

add(T, "medium", "subjective",
    "Explain the difference between paging and segmentation as memory management schemes.",
    5, reference_answers=[
        "Paging divides both physical and logical memory into fixed-size blocks called pages "
        "and frames, eliminating external fragmentation but potentially causing internal "
        "fragmentation within a page. Segmentation divides a program into variable-sized "
        "logical units such as functions or data structures that map more naturally onto the "
        "program's structure, but can suffer from external fragmentation since segment sizes vary.",
        "Paging uses equal fixed-size chunks that don't correspond to logical program units, "
        "which simplifies memory allocation but can waste space inside the last page used. "
        "Segmentation matches memory divisions to the program's actual logical structure but "
        "leaves gaps of unusable free memory scattered between variable-sized segments over time.",
    ])

add(T, "medium", "coding",
    "Simulate First-Come-First-Served CPU scheduling. Read an integer n, then n burst times "
    "(processes arrive in the given order at time 0, one after another with no gaps). Print "
    "the average waiting time, rounded to 2 decimal places.",
    7, language="python",
    starter_code="n = int(input())\nbursts = list(map(int, input().split()))\n# your code here\n",
    test_cases=[
        {"input": "3\n5 3 8", "expected_output": "4.33"},
        {"input": "1\n10", "expected_output": "0.00"},
        {"input": "4\n2 2 2 2", "expected_output": "3.00"},
    ])


# =====================================================================
# TOPIC 5 — Computer Networks
# =====================================================================
T = "Computer Networks"

add(T, "easy", "mcq",
    "Which OSI layer is primarily responsible for routing packets between different networks?",
    2, options=["Data Link layer", "Network layer", "Transport layer", "Session layer"],
    correct_option_index=1)

add(T, "easy", "mcq",
    "Which transport-layer protocol is connection-oriented and guarantees ordered, reliable delivery?",
    2, options=["UDP", "IP", "TCP", "ICMP"],
    correct_option_index=2)

add(T, "medium", "subjective",
    "Explain the key differences between TCP and UDP, and give a scenario where each is preferred.",
    5, reference_answers=[
        "TCP is connection-oriented, establishing a handshake before data transfer, and "
        "guarantees reliable, ordered delivery with retransmission of lost packets - suited to "
        "things like file transfer or web pages where correctness matters more than speed. UDP "
        "is connectionless with no delivery guarantee or ordering, but has lower overhead and "
        "latency, making it better for real-time applications like video calls or online "
        "gaming where a dropped packet is preferable to a delayed one.",
        "TCP trades speed for reliability through acknowledgments, retransmission, and "
        "congestion control, which suits applications needing every byte to arrive correctly. "
        "UDP skips all of that overhead and just sends packets, which suits latency-sensitive "
        "streaming or gaming traffic that can tolerate occasional loss.",
    ])

add(T, "medium", "subjective",
    "Explain what DNS does and why it's needed.",
    4, reference_answers=[
        "DNS (Domain Name System) translates human-readable domain names like example.com "
        "into the numeric IP addresses computers actually use to locate each other on a "
        "network, functioning as a distributed, hierarchical lookup service so users don't "
        "need to memorize IP addresses.",
        "It's essentially the internet's phonebook - it resolves a domain name into the IP "
        "address of the server that hosts it, which is necessary because routing between "
        "machines happens using IP addresses, not names.",
    ])


# =====================================================================
# TOPIC 6 — Python Programming
# =====================================================================
T = "Python Programming"

add(T, "easy", "mcq",
    "Which of these built-in Python types is mutable?",
    2, options=["tuple", "str", "list", "int"],
    correct_option_index=2)

add(T, "easy", "mcq",
    "What does len() return when called on a dictionary?",
    2, options=["The number of keys", "The number of values (may differ from keys if duplicated)",
                "The total number of characters across all keys", "It raises an error"],
    correct_option_index=0)

add(T, "medium", "subjective",
    "Explain the difference between a list and a tuple in Python, and when you'd choose one "
    "over the other.",
    4, reference_answers=[
        "A list is mutable - its contents can be changed, added to, or removed after creation "
        "- while a tuple is immutable, meaning once created its contents can't change. Lists "
        "are better for collections that need to grow or be modified, while tuples are better "
        "for fixed groups of values, such as coordinates, and can be used as dictionary keys "
        "since they're hashable, unlike lists.",
        "Tuples are immutable and slightly faster/more memory-efficient, making them suitable "
        "for fixed data that shouldn't change, such as returning multiple values from a "
        "function. Lists allow in-place modification, which suits data that grows or changes "
        "over the program's lifetime.",
    ])

add(T, "medium", "subjective",
    "Explain, at a conceptual level, what a Python decorator does.",
    5, reference_answers=[
        "A decorator is a function that takes another function as input and returns a new "
        "function that usually adds some behavior before or after calling the original, "
        "without modifying the original function's own code - commonly used for things like "
        "logging, timing, or access control that should apply across many functions.",
        "It's a way to wrap a function with extra functionality using the @decorator syntax, "
        "letting you inject behavior like caching or authentication checks around a function "
        "call while keeping the function's own logic untouched and reusable.",
    ])

add(T, "easy", "coding",
    "Read a line of space-separated integers and print their sum and average, with the "
    "average rounded to 2 decimal places, separated by a single space (sum then average).",
    5, language="python",
    starter_code="nums = list(map(int, input().split()))\n# your code here\n",
    test_cases=[
        {"input": "1 2 3 4 5", "expected_output": "15 3.00"},
        {"input": "10", "expected_output": "10 10.00"},
        {"input": "-2 2", "expected_output": "0 0.00"},
    ])

add(T, "medium", "coding",
    "Read a sentence (a line of words separated by single spaces). Print the most frequent "
    "word. If there is a tie, print whichever tied word appears first in the sentence.",
    6, language="python",
    starter_code="words = input().split()\n# your code here\n",
    test_cases=[
        {"input": "the cat sat on the mat the cat ran", "expected_output": "the"},
        {"input": "a b a b c", "expected_output": "a"},
        {"input": "single", "expected_output": "single"},
    ])

add(T, "medium", "coding",
    "Read an integer n, then n integers. Print them with duplicates removed, preserving "
    "the order of first appearance, space-separated on one line.",
    6, language="python",
    starter_code="n = int(input())\narr = list(map(int, input().split()))\n# your code here\n",
    test_cases=[
        {"input": "6\n4 2 4 1 2 9", "expected_output": "4 2 1 9"},
        {"input": "3\n5 5 5", "expected_output": "5"},
        {"input": "4\n1 2 3 4", "expected_output": "1 2 3 4"},
    ])


db.commit()
count = db.query(models.QuestionBankItem).count()
print(f"Question bank now has {count} items across "
      f"{db.query(models.QuestionBankItem.topic).distinct().count()} topics.")
db.close()
