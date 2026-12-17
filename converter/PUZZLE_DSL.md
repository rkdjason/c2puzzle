# Puzzle DSL

Puzzle DSL is the executable intermediate language between the supported C
subset and a themed natural-language puzzle.

```text
C source
  -> Clang JSON AST
  -> complete normalized source AST
  -> PUZZLE-DSL-1
       |-> Puzzle Core IR (private CFG) -> byte-memory executor
       `-> natural-language puzzle (public renderer)
```

The backend-neutral CFG is specified separately in
[`PUZZLE_CORE_IR.md`](PUZZLE_CORE_IR.md). Puzzle DSL is both the concrete
reference semantics and the public-renderer input. The independent Core
byte-memory executor is used for differential validation; the public puzzle
is not rendered from the Core CFG.

The JSON file `private/program_dsl.json` is the canonical syntax.  The file
`private/program.pdsl` is a stable textual rendering of the same tree.  The
public garden-festival rulebook is a separate presentation of that DSL; it is
not the definition of the execution semantics.  The optional
`state-transition` presentation projects several DSL statements onto one
public Phase while retaining their complete many-to-one provenance in a
private ledger.  This presentation does not change the executable DSL.

## 1. Static syntax

The implemented grammar is:

```text
type t ::= signed and unsigned C integer types
         | struct C *
         | scalar *
         | fixed scalar arrays t[N]
         | fixed array types stored in record fields

expr e ::= integer(n)
         | text(s)
         | name(x)
         | size_of(t)
         | unary(op, e)
         | binary(op, e1, e2)
         | call(f, [e1, ..., en])
         | field(e, member)
         | slot(e1, e2)
         | assignment(l, e)

stmt s ::= declare(move, x, t, e?)
         | action(move, e)
         | if(move, e, [s*], [s*])
         | while(move, e, [s*])
         | for(move, [s*], e, e, [s*])
         | return(move, e?)

program ::= records, functions, entry main
```

Every statement has a unique `Move-NN` identifier and source-line metadata.
The supported external calls are closed to `scanf`, `malloc`, `free`,
`memset`, `memcpy`, `strcpy`, `write`, `strlen`, and `getpid`.
Any other external call makes DSL construction fail.

The textual syntax uses the following corresponding forms:

```text
record C size N align A { field ... }
function f(x : t, ...) -> t { ... }

move M: let x : t;
move M: let x : t = e;
move M: alloc p : C;
move M: set x = e;
move M: store l = e;
move M: free p;
move M: if e { ... } else { ... }
move M: while e { ... }
move M: for { init; condition; step; body; }
move M: return e;
```

## 2. Runtime state

A concrete DSL state is

```text
State = (current Move, call stack, environments, heap, input, status, trace)
```

An environment maps local variable names to integer values or object
pointers.  The concrete input is either one integer or one nonempty,
whitespace-free ASCII text token.  The heap maps fresh object identifiers to:

```text
HeapObject = (record type, alive flag, field values)
BufferObject = (storage class, alive flag, element type, byte size, elements)
Pointer    = (object identifier, byte offset)
Location   = variable | (object, field, optional array index) | (buffer, byte offset, width)
```

The status is either `running`, `returned(value)`, or:

```text
broken(OOB, Move, details)
broken(UseAfterFree, Move, details)
broken(DoubleFree, Move, details)
```

Execution stops at the first broken Move.

## 3. Expression semantics

Expressions are evaluated left to right, except that `&&` and `||` use C
short-circuit evaluation.  Integer variables are coerced to their declared C
width and signedness.  Arithmetic expressions use the usual common integer
type derivable from the normalized operand types.  This is a reference model
for the supported examples; literal suffixes and explicit casts are not yet
retained by the source normalizer, so arbitrary C integer-conversion behavior
is outside the current correspondence claim.

Source-level `typedef` names whose underlying types are already in the subset
are recursively canonicalized before DSL construction.  For example,
`typedef long ssize_t` uses the existing signed 64-bit `long` rules; it does not
introduce a new scalar or puzzle rule.

`scanf("%d", &x)` writes the supplied concrete integer through its final
address argument.  `scanf("%s", dst)` encodes the supplied ASCII text token as
bytes and writes those bytes followed by NUL.  `scanf("%Ns", dst)` first keeps
at most `N` bytes and then writes NUL.  Each destination byte is bounds-checked,
and each supported successful conversion returns 1.  Other format strings are
rejected during DSL construction.

A typed `malloc(sizeof(struct C))` declaration creates a fresh live object of
record `C`.  A scalar-pointer declaration initialized by `malloc(N)` creates an
N-byte raw heap buffer.  A local declaration `t a[N]` creates a stack buffer
whose lifetime ends when its function returns.  All allocations are assumed to
succeed, matching the public puzzle's world rule.

For one-byte buffers, `memset(dst, value, count)` writes `count` consecutive
elements and `memcpy(dst, src, count)` copies `count` consecutive elements.
Every source and destination element is bounds-checked in the reference
semantics.  `strcpy(dst, src)` reads bytes from `src` until the first NUL and
copies the bytes including that NUL to `dst`; every read and write observes the
same bounds and lifetime rules.  A source with no reachable initialized NUL is
rejected as a broken execution.  Wider-element and arbitrary libc behavior are
outside this phase.

`write(fd, src, count)` evaluates all three arguments.  A negative descriptor
returns -1 without observing `src`.  A nonnegative descriptor is assumed to
accept the request, checks that the complete `count`-byte source span is live
and in bounds, and returns `count`.  This models the source-memory safety effect
needed for OOB/UAF analysis; descriptor tables, partial writes, signals, files,
sockets, and other operating-system effects remain outside the DSL.

`strlen(src)` performs consecutive one-byte reads beginning at `src` and
returns the number of bytes before the first NUL.  Every visited byte observes
the ordinary bounds, lifetime, and initialization rules, so an unterminated
object reaches OOB at the first read beyond its extent.  `getpid()` returns the
stable positive representative value 1.  This deterministic environment
contract preserves the call's scalar data flow but does not claim equality
with the host operating system's actual process identifier.

## 4. Memory transition rules

Let `H[o]` be the memory object selected by pointer `(o, k)`.

### Allocation

```text
p := alloc C
```

creates a fresh object `o`, initializes `H[o].alive = true`, records its
declared fields and bounds, and assigns `p = (o, 0)`.

### Pointer aliases

Pointer assignment copies an object identifier and byte offset, not the
memory object.  Thus:

```text
E(p) = (o, k)
q := p       implies E(q) := (o, k)

write(p.f, v) updates H[o].f := v, provided k = 0
read(q.f)    returns H[o].f, provided k = 0
```

When `E(p) = E(q)`, both operations select the same memory entry and offset.  A write
through `p` is therefore visible through `q`.  Likewise, `free(p)` sets
`H[o].alive = false`, so a later field access through `q` reaches
`broken(UseAfterFree, current Move, ...)`.  Passing a pointer as a function
argument applies the same pointer-copy rule to the callee parameter.

The natural-language puzzle states this using *name cards*: copying or
passing a pavilion name makes another card refer to the same pavilion and
does not raise a new pavilion.  Changes and packing-away operations are
shared by all cards naming that pavilion.

### Array access

For a record field declared as an array of length `N`, location `field[i]` is
valid exactly when:

```text
0 <= i < N
```

If the object is live and the index is invalid, a read or write transitions to
`broken(OOB, current Move, ...)`.

The same rule applies to local and raw heap buffers.  Their execution result
also records `storage = stack` or `storage = heap`, allowing the DSL result to
be compared with AddressSanitizer's `stack-buffer-overflow` or
`heap-buffer-overflow` class.

### Typed pointer arithmetic and dereference

For a pointer `p = (o, k)` whose pointee type has byte width `w`, the supported
integer-offset operations are:

```text
E(p + i) = (o, k + i*w)
E(i + p) = (o, k + i*w)
E(p - i) = (o, k - i*w)
```

`*(p + i)` reads or writes `w` bytes at the resulting offset.  The access is
valid exactly when `[k + i*w, k + (i+1)*w)` lies inside `[0, H[o].size)` and
the object is alive.  Thus `int *p` advances by `sizeof(int)`, while
`unsigned char *p` advances by one byte.  `a[i]` and `*(a + i)` share this
location rule.  Merely computing an out-of-range pointer does not break a
move; the later load, store, library operation, or `free` performs the check.

### Lifetime

Reading or writing any field of an object with `alive = false` transitions to
`broken(UseAfterFree, current Move, ...)`.

`free p` changes the selected live object's flag to false.  Freeing the same
object again transitions to `broken(DoubleFree, current Move, ...)`.

### Control flow

Statements in a block execute in source order.  An `if` evaluates its
condition once and executes only the selected branch.  `return` immediately
ends the current function and supplies its value to the caller.

`while(e) s` tests `e` before each iteration.  A supported
`for(init; condition; step) body` executes `init` once and then repeatedly
tests `condition`, runs `body`, and evaluates `step`.  The reference executor
uses a 100,000-iteration limit to reject nonterminating puzzle runs.

## 5. C-to-DSL translation

The translation is syntax directed.  Write `T_e(e)` for expressions and
`T_s(s)` for statements.

```text
T_e(n)               = integer(n)
T_e("s")             = text("s")
T_e(x)               = name(x)
T_e(op e)            = unary(op, T_e(e))
T_e(e1 op e2)        = binary(op, T_e(e1), T_e(e2))
T_e(f(args))         = call(f, map(T_e, args))
T_e(e.member)        = field(T_e(e), member)
T_e(e->member)       = field(T_e(e), member)
T_e(e1[e2])          = slot(T_e(e1), T_e(e2))
T_e(l = e)           = assignment(T_e(l), T_e(e))
```

For supported typed pointers, the generic unary and binary clauses give the
following memory forms:

```text
T_e(*(p + i))         = unary(*, binary(+, T_e(p), T_e(i)))
T_e(*(p - i))         = unary(*, binary(-, T_e(p), T_e(i)))
T_e(&(a[i]))          = unary(&, slot(T_e(a), T_e(i)))
```

In particular, pointer copying is translated without allocating a new
object:

```text
T_s(struct C *q = p) = declare(fresh(), q, struct C *, name(p))
```

```text
T_s({s1; ...; sn})   = T_s(s1) ++ ... ++ T_s(sn)
T_s(t x;)            = declare(fresh(), x, t, none)
T_s(t x = e;)        = declare(fresh(), x, t, T_e(e))
T_s(if(e) s1 else s2)= if(fresh(), T_e(e), T_s(s1), T_s(s2))
T_s(while(e) s)      = while(fresh(), T_e(e), T_s(s))
T_s(for(i;c;u) s)    = for(fresh(), T_s(i), T_e(c), T_e(u), T_s(s))
T_s(return e;)       = return(fresh(), T_e(e))
T_s(e;)              = action(fresh(), T_e(e))
```

Complete record definitions are translated to record layouts.  Complete
function definitions are translated in source order.  The `fresh()` operation
assigns the next global Move identifier and records the original AST kind,
function, and source line in `statement_ledger.json`.

## 6. Correspondence boundary

The desired state relation `R(CState, DSLState)` requires:

1. the C source statement and DSL Move correspond in the ledger;
2. corresponding local variables have the same typed value;
3. every modeled C allocation has one DSL object with the same byte size and layout;
4. pointer aliases select the same object and corresponding byte offset;
5. object lifetime and array indices agree;
6. `%s` input denotes the same byte sequence and trailing NUL in both states.

The intended soundness statement is:

```text
if R(CState, DSLState)
and the DSL reaches broken(K, M) on input x,
then the frozen supported C program reaches the corresponding invalid access
at ledger[M].source_line on the same input x.
```

This statement is not yet a mechanized proof.  The concrete DSL interpreter
and the AddressSanitizer replay provide two independently executable results
that can be compared for each submitted input.  The current claim is limited
to the documented C subset and successful `scanf`/allocation environment.

The current BOF extension covers fixed local arrays, raw `malloc(N)` scalar
buffers, direct indexed reads/writes, typed integer-offset pointer arithmetic
and dereference, `while`/regular `for` loops, one-byte
`memset`/`memcpy`, one whitespace-free ASCII `%s`/`%Ns` input, basic `strcpy`,
successful nonnegative-descriptor `write` source-span observation, `strlen`
NUL scanning, and deterministic `getpid`.
Whitespace-containing, non-ASCII, or multiple inputs, other string
APIs and formats, pointer-pointer subtraction or ordering, pointer casts and
reinterpretation, structure pointer arithmetic, variable-length or
multidimensional arrays, global arrays, locale-sensitive text behavior, and
arbitrary library implementations are not included in the correspondence claim.

## 7. Commands

Generate a program, its DSL, and the public puzzle:

```powershell
py -3 converter/run.py program.c --output-dir game-output
```

Execute the generated DSL on one input:

```powershell
py -3 converter/puzzle_dsl.py game-output 16
```

For a string-input program, pass one whitespace-free token instead:

```powershell
py -3 converter/puzzle_dsl.py game-output AAAAAAAA
```

Replay the same input on the frozen C source under AddressSanitizer:

```powershell
py -3 converter/program_verify.py game-output 16
```

The verifier accepts the same string token for string-input programs:

```powershell
py -3 converter/program_verify.py game-output AAAAAAAA
```
