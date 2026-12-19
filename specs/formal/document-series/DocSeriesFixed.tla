-------------------------- MODULE DocSeriesFixed --------------------------
(* Patched allocate_document_number (branch fix/document-number-digit-extension):
   before checking a candidate, take pg_advisory_xact_lock("document-number:"+n),
   held to the end of the transaction. Worker 1 = serializable invoice/cancel
   command: its snapshot is taken at transaction start; a unique violation on
   document_number_pkey is retried (is_retryable). Worker 2 = read-committed
   donation/receipt command: each statement sees committed rows; no retry.
   Overlap = TRUE: both series format the same numbers (worst case, as if the
   validation were bypassed, e.g. an old series used for cancellations).    *)
EXTENDS Naturals, FiniteSets
CONSTANTS Docs, Overlap, MaxRetries
Series == {1, 2}
SER == 1  RC == 2
Num(s, i) == IF Overlap THEN i ELSE <<s, i>>
Bound == 2 * Docs + 2

VARIABLES next, pc, cand, serial, registry, pending, held, snap, issued,
          unhandled, retries
vars == <<next, pc, cand, serial, registry, pending, held, snap, issued, unhandled, retries>>

Init == /\ next = [s \in Series |-> 1]
        /\ pc = [s \in Series |-> "begin"]
        /\ cand = [s \in Series |-> 0]
        /\ serial = [s \in Series |-> 0]
        /\ registry = {}
        /\ pending = [s \in Series |-> {}]
        /\ held = [s \in Series |-> {}]       \* advisory number locks
        /\ snap = [s \in Series |-> {}]
        /\ issued = [s \in Series |-> {}]
        /\ unhandled = {}
        /\ retries = 0

Visible(s) == IF s = SER THEN snap[s] ELSE registry
Finished(s) == Cardinality(issued[s]) >= Docs \/ s \in unhandled

Begin(s) == /\ pc[s] = "begin" /\ ~Finished(s)
            /\ snap' = [snap EXCEPT ![s] = registry]
            /\ cand' = [cand EXCEPT ![s] = next[s]]   \* serial being checked
            /\ pc' = [pc EXCEPT ![s] = "lock"]
            /\ UNCHANGED <<next, serial, registry, pending, held, issued, unhandled, retries>>

\* advisory lock on the candidate number: wait while the other txn holds it
Lock(s) == /\ pc[s] = "lock" /\ cand[s] <= next[s] + Bound
           /\ \A o \in Series \ {s} : Num(s, cand[s]) \notin held[o]
           /\ held' = [held EXCEPT ![s] = @ \cup {Num(s, cand[s])}]
           /\ pc' = [pc EXCEPT ![s] = "check"]
           /\ UNCHANGED <<next, cand, serial, registry, pending, snap, issued, unhandled, retries>>

Check(s) == /\ pc[s] = "check"
            /\ IF Num(s, cand[s]) \in Visible(s)
               THEN /\ cand' = [cand EXCEPT ![s] = @ + 1] /\ pc' = [pc EXCEPT ![s] = "lock"]
                    /\ UNCHANGED serial
               ELSE /\ serial' = [serial EXCEPT ![s] = cand[s]] /\ pc' = [pc EXCEPT ![s] = "insert"]
                    /\ UNCHANGED cand
            /\ UNCHANGED <<next, registry, pending, held, snap, issued, unhandled, retries>>

Abort(s) == /\ held' = [held EXCEPT ![s] = {}]
            /\ pending' = [pending EXCEPT ![s] = {}]
            /\ pc' = [pc EXCEPT ![s] = "begin"]

Insert(s) == /\ pc[s] = "insert"
             /\ \A o \in Series \ {s} : Num(s, serial[s]) \notin pending[o]
             /\ IF Num(s, serial[s]) \in registry
                THEN /\ Abort(s)
                     /\ IF s = SER /\ retries < MaxRetries
                        THEN /\ retries' = retries + 1 /\ UNCHANGED unhandled
                        ELSE /\ unhandled' = unhandled \cup {s} /\ UNCHANGED retries
                     /\ UNCHANGED <<next, cand, serial, registry, snap, issued>>
                ELSE /\ pending' = [pending EXCEPT ![s] = {Num(s, serial[s])}]
                     /\ pc' = [pc EXCEPT ![s] = "commit"]
                     /\ UNCHANGED <<next, cand, serial, registry, held, snap, issued, unhandled, retries>>

Commit(s) == /\ pc[s] = "commit"
             /\ registry' = registry \cup pending[s]
             /\ issued' = [issued EXCEPT ![s] = @ \cup {serial[s]}]
             /\ next' = [next EXCEPT ![s] = serial[s] + 1]
             /\ Abort(s)
             /\ UNCHANGED <<cand, serial, snap, unhandled, retries>>

Done == /\ \A s \in Series : Finished(s) /\ pc[s] = "begin"
        /\ UNCHANGED vars

Next == Done \/ \E s \in Series : Begin(s) \/ Lock(s) \/ Check(s) \/ Insert(s) \/ Commit(s)
Spec == Init /\ [][Next]_vars

UniqueNumbers == \A s, t \in Series : \A i \in issued[s] : \A j \in issued[t] :
                   (Num(s, i) = Num(t, j)) => (s = t /\ i = j)
NoUnhandledFailure == unhandled = {}
Gapless == \A s \in Series : issued[s] = 1..Cardinality(issued[s])
=============================================================================
