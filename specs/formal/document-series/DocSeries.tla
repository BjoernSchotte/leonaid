---------------------------- MODULE DocSeries ----------------------------
(* Model of allocate_document_number (adapters/postgres/document_series.py
   L152-204) + register_document_number trigger / document_number PK
   (migrations/versions/0063_document_series.py).
   Two series (e.g. invoice "R"/w4 and pledge "R0"/w3), one worker each.
   Each series row is locked by its own worker, so series never block each
   other. Abstraction: the skip loop sees only COMMITTED registry entries
   (true for READ COMMITTED; for SERIALIZABLE the snapshot is older, which
   only weakens it further). Overlap = TRUE means Num(1,i) = Num(2,i)
   (what the R/R0 configuration produces); FALSE = prefix-free config.  *)
EXTENDS Naturals, FiniteSets
CONSTANTS Docs, Overlap
Series == {1, 2}
Num(s, i) == IF Overlap THEN i ELSE <<s, i>>

VARIABLES next, pc, cand, serial, registry, pending, issued, failed
vars == <<next, pc, cand, serial, registry, pending, issued, failed>>

Init == /\ next = [s \in Series |-> 1]
        /\ pc = [s \in Series |-> "alloc"]
        /\ cand = [s \in Series |-> 0]
        /\ serial = [s \in Series |-> 0]
        /\ registry = {}             \* committed document_number rows
        /\ pending = [s \in Series |-> {}]  \* uncommitted inserts
        /\ issued = [s \in Series |-> <<>>] \* serials issued per series (as set)
        /\ failed = {}

Done(s) == Cardinality(DOMAIN issued[s]) >= Docs \/ s \in failed

\* allocate: lock row, take next_number, skip committed numbers, CAS-advance
Alloc(s) == /\ pc[s] = "alloc" /\ ~Done(s)
            /\ LET first == CHOOSE k \in next[s]..(next[s]+2*Docs+2) :
                               /\ Num(s, k) \notin registry
                               /\ \A j \in next[s]..(k-1) : Num(s, j) \in registry
               IN /\ serial' = [serial EXCEPT ![s] = first]
                  /\ cand' = [cand EXCEPT ![s] = Num(s, first)]
                  /\ next' = [next EXCEPT ![s] = first + 1]
            /\ pc' = [pc EXCEPT ![s] = "insert"]
            /\ UNCHANGED <<registry, pending, issued, failed>>

\* INSERT INTO document_number: waits while another txn holds the key
\* uncommitted; raises unique_violation if it is committed.
Insert(s) == /\ pc[s] = "insert"
             /\ \A o \in Series \ {s} : cand[s] \notin pending[o]
             /\ IF cand[s] \in registry
                THEN /\ failed' = failed \cup {s}      \* UniqueViolationError, txn rolls back
                     /\ next' = [next EXCEPT ![s] = serial[s]]  \* counter update rolled back
                     /\ pc' = [pc EXCEPT ![s] = "alloc"]
                     /\ UNCHANGED <<pending>>
                ELSE /\ pending' = [pending EXCEPT ![s] = @ \cup {cand[s]}]
                     /\ pc' = [pc EXCEPT ![s] = "commit"]
                     /\ UNCHANGED <<failed, next>>
             /\ UNCHANGED <<cand, serial, registry, issued>>

Commit(s) == /\ pc[s] = "commit"
             /\ registry' = registry \cup pending[s]
             /\ pending' = [pending EXCEPT ![s] = {}]
             /\ issued' = [issued EXCEPT ![s] = [k \in DOMAIN @ \cup {serial[s]} |-> TRUE]]
             /\ pc' = [pc EXCEPT ![s] = "alloc"]
             /\ UNCHANGED <<next, cand, serial, failed>>

Next == \E s \in Series : Alloc(s) \/ Insert(s) \/ Commit(s)
Spec == Init /\ [][Next]_vars

\* --- properties ---
\* Every committed number is held by exactly one series/serial (DB PK).
UniqueNumbers == \A s, t \in Series : \A i \in DOMAIN issued[s] : \A j \in DOMAIN issued[t] :
                   (Num(s, i) = Num(t, j)) => (s = t /\ i = j)
\* No command fails with an unhandled UniqueViolationError.
NoUniqueViolation == failed = {}
\* ADR-0015: "one gapless counter per document kind and prefix".
Gapless == \A s \in Series : DOMAIN issued[s] = 1..Cardinality(DOMAIN issued[s])
=============================================================================
