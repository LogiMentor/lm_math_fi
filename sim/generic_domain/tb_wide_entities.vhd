-- SPDX-License-Identifier: Apache-2.0
-- Copyright 2026 LogiMentor
--
-- Replays wide_entity_vectors.txt against the four quantizing entities,
-- lm_math_fi_add_sub, lm_math_fi_format, lm_math_fi_mult and
-- lm_math_fi_mult_add, at widths up to 64 bits.
--
-- tb_quantize_wide_vectors replays f_lm_quantize on wide formats. The entities
-- compose it with arithmetic of their own: a product of up to 64 bits, mixed
-- signedness, a 65-bit sum, a 55-bit accumulator. A case of this bench is one
-- instance, with its generics fixed, so this bench lists its cases itself, and
-- computes every input itself: the file supplies expected values, not the
-- cases or the inputs they are expected for.
--
-- THE BENCH STATES THE REQUIREMENT. THE FILE ONLY SUPPLIES DATA.
--
--   W1  EDGES. For every case, every edge this bench computes for it (EDGES
--       below) must be present, with the operands this bench computes.
--   W2  SEEDED SAMPLES. For every case, C_SAMPLES samples must be present,
--       sample k carrying the operands this bench draws for it from its own
--       seeded stream (SAMPLES below). The seed and the sampling policy are
--       this bench's; the file supplies neither, so it cannot substitute easy
--       values for the samples.
--   W3  CASES. The file must declare exactly this bench's cases, each at its
--       position in this bench's canonical order (CASES below); a declaration
--       that is not this bench's case at that position fails, naming both.
--       The order decides which block of the stream a case receives, and it
--       is this bench's, so the file cannot choose that block.
--   W4  ORDER AND COUNT. Within a case the rows must be strictly increasing in
--       (kind, index), and the case must carry exactly its edges plus
--       C_SAMPLES rows. As in tb_quantize_vectors, a strictly increasing
--       sequence drawn from a finite set, as long as the set, is that set in
--       order.
--
--   CASES. In canonical order, strictly increasing (entity, a_w, a_bp,
--   a_type, b_w, b_bp, b_type, c_w, c_bp, n_w, n_bp, n_type, rounding,
--   overflow, direction), with the entities numbered add_sub 0, format 1,
--   mult 2 and mult_add 3, the operands a, b and c and the result n given as
--   width, binary point and signedness, and zero for a field the entity does
--   not have. This bench asserts that its own list is in that order. Every
--   signedness, rounding mode and overflow mode below that is not named is
--   every one the package accepts, asked of lm_math_fi_pkg through
--   tb_wide_pkg, so a mode added to the package is required on the next run.
--     add_sub   (54,4) +/- (54,4) -> (54,2): every signedness, rounding mode
--               and overflow mode, both directions.
--     format    the six geometries of tb_quantize_wide_vectors: every
--               signedness, rounding mode and overflow mode.
--     mult      (30,28) x (30,28) -> (32,28), every pair of operand
--               signednesses, the result signed unless both are unsigned,
--               truncated (C_LM_TRUNC) and rounded (C_LM_ROUND), each with
--               every overflow mode; the same operands -> (60,56), the exact
--               product, truncated and wrapping; and Q1.31 x Q1.31 -> Q1.31,
--               (32,31) signed throughout, truncated and rounded, each with
--               every overflow mode.
--     mult_add  (24,12) x (24,12), whose product has binary point 24, with the
--               addend's binary point below it, (48,16) -> (32,10), and above
--               it, (56,30) -> (64,28), the latter wider than the internal
--               result: every signedness and overflow mode, both directions,
--               each with C_LM_FLOOR and C_LM_ROUND_AWAY; and (32,31) x (32,31)
--               +/- (64,62) -> (32,31), a 64-bit product aligned with its
--               addend: every signedness and overflow mode, both directions,
--               each with C_LM_ROUND_EVEN, C_LM_CEIL and C_LM_TRUNC_ZERO.
--
--   EDGES. Edge ids are per entity, and an operand an edge does not name is
--   zero. The corners are the six of tb_wide_pkg (zero, one, all_ones,
--   msb_only, max_signed, msb_or_one), at each operand's own width.
--     format    the catalogue of tb_wide_pkg for the case's geometry, ids 0 to
--               17, each where it applies.
--     add_sub, mult
--               ids 0 to 35: corner i of operand a and corner j of operand b
--               at id 6i + j.
--     mult_add  ids 0 to 215: corners i, j and k of operands a, b and c at id
--               36i + 6j + k.
--     mult_add  216 cancel, 217 cancel_past, 218 cancel_short: a is the bit
--               below its MSB alone and b its signed maximum, so the product is
--               positive in either signedness; c is the product in c's format,
--               then one LSB more, then one less, negated when the case adds.
--               The exact result is 0, then -1 and 1 LSB of c, except when
--               unsigned operands are added, where c is just a large value.
--     mult, in the Q1.31 cases only:
--               36 q131_trunc_pair  1501030296 x 226166666
--               37 q131_round_pair  1073754169 x 2122434021
--               the two pairs, as raw values, on which a float64 product is
--               one LSB off exact arithmetic, truncating and rounding.
--     add_sub   ids 36 to 43: catalogue ids 6 to 13, the ties in the dropped
--               bits and their neighbours, on operand a against the result
--               geometry, each where it applies.
--
--   SAMPLES. Plain xorshift64 (tb_wide_pkg), one stream for the whole file,
--   seeded from C_SEED, a constant of this bench, and never re-seeded. It
--   runs C_WARMUP steps; each sample then takes C_OPERANDS steps, for operands
--   a, b and c in that order, each reduced to its width, so that an operand
--   the entity does not have is zero; through the cases in canonical order,
--   and the samples of each in order. Operand j (1 to 3) of sample k of case
--   c is therefore stream output (c x C_SAMPLES + k) x C_OPERANDS + j.
--
--   The manifest is enforced on top, because it catches a file inconsistent
--   with itself:
--     #! 0 <total>                        expected number of rows
--     #! 1 <case> <entity> <a_w> <a_bp> <a_type> <b_w> <b_bp> <b_type>
--          <c_w> <c_bp> <n_w> <n_bp> <n_type> <rounding> <overflow>
--          <direction> <count>            one case and its expected rows
--     #! 2 <seed>                         the sample seed
--   A file must state the seed, for its readers, exactly once, and it must be
--   C_SEED; a missing statement fails naming C_SEED, and a second statement,
--   or another value, fails naming both values.
--
--   Every field is a whitespace-separated token, read by tb_wide_pkg. Integer
--   fields are decimal; operands, expected values and the seed are exactly 16
--   hex digits. A token with more or fewer digits, two fields joined into one
--   token, or text after the last field fails, naming the line.
--
--   Each row is applied to its case's instance alone, through a clock of its
--   own, and held for the entity's latency function plus two clocks before the
--   output is compared. This bench checks values, not latency; tb_latency
--   measures latency.
--
--   scripts/gen_format_vectors.py mirrors the cases, the edges and the stream,
--   and emits in the canonical order. A generator that does not must be
--   changed to, because the requirement is this bench's, not the file's.
--
-- The runner copies the vector file next to the work library before running.

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

library lm_math_fi_lib;
use lm_math_fi_lib.lm_math_fi_pkg.all;
use lm_math_fi_lib.tb_wide_pkg.all;

entity tb_wide_entities is
  generic(
    g_vector_file : string := "wide_entity_vectors.txt"
    );
end entity tb_wide_entities;

architecture a_tb of tb_wide_entities is

  constant C_SAMPLES  : integer := 32;
  constant C_WARMUP   : integer := 8;
  constant C_OPERANDS : integer := 3;

  -- W2: the seed of the one sample stream. The file must restate it exactly
  -- once, and can never change it.
  constant C_SEED : t_word := x"D1B54A32D192ED03";

  -- The entities, numbered in the canonical order.
  constant E_ADD_SUB  : integer := 0;
  constant E_FORMAT   : integer := 1;
  constant E_MULT     : integer := 2;
  constant E_MULT_ADD : integer := 3;

  -- The instances' pipeline depths.
  constant C_ADD_SUB_INPUT   : natural := 1;
  constant C_ADD_SUB_OUTPUT  : natural := 1;
  constant C_FORMAT_STAGES   : natural := 1;
  constant C_MULT_STAGES     : natural := 1;
  constant C_MULT_ADD_STAGES : natural := 1;

  -- The two Q1.31 reproducer pairs, as raw values.
  constant C_Q131_TRUNC_A : natural := 1501030296;
  constant C_Q131_TRUNC_B : natural := 226166666;
  constant C_Q131_ROUND_A : natural := 1073754169;
  constant C_Q131_ROUND_B : natural := 2122434021;

  -- The first of the three edges that cancel a product.
  constant C_CANCEL_EDGE : integer := 216;

  constant C_MAX_EDGES : integer := 219;
  constant C_MAX_CASES : integer := 1024;
  constant C_KEY_LEN   : integer := 15;

  type t_case is record
    entity_id : integer;
    aw        : integer;
    abp       : integer;
    at        : integer;
    bw        : integer;
    bbp       : integer;
    bt        : integer;
    cw        : integer;
    cbp       : integer;
    nw        : integer;
    nbp       : integer;
    nt        : integer;
    rnd       : integer;
    ovf       : integer;
    dir       : integer;
  end record;
  type t_case_array is array (natural range <>) of t_case;
  type t_key is array (1 to C_KEY_LEN) of integer;
  type t_operands is array (1 to C_OPERANDS) of t_word;
  type t_int_list is array (natural range <>) of integer;

  constant C_NO_CASE : t_case := (others => -1);

  constant C_REQUIRED_ARITHS : t_mode_set := f_valid_arith_modes;
  constant C_REQUIRED_ROUNDS : t_mode_set := f_valid_round_modes;
  constant C_REQUIRED_OVFS   : t_mode_set := f_valid_overflow_modes;

  -- The format geometries: those of tb_quantize_wide_vectors, in its
  -- canonical order.
  type t_geometry is record
    ow  : integer;
    obp : integer;
    nw  : integer;
    nbp : integer;
  end record;
  type t_geometry_list is array (natural range <>) of t_geometry;
  constant C_FORMAT_GEOMETRIES : t_geometry_list := (
    (32, 31, 64, 62), (48, 24, 24, 12), (48, 40, 18, 16),
    (54, 4, 54, 2), (64, 40, 20, 0), (64, 62, 32, 31));

  -- The addend and result formats of the mult_add cases whose addend is not
  -- aligned with the product, and the rounding modes they name.
  constant C_MULT_ADD_GEOMETRIES : t_geometry_list := (
    (48, 16, 32, 10), (56, 30, 64, 28));
  constant C_MULT_ADD_ROUNDS : t_int_list := (C_LM_FLOOR, C_LM_ROUND_AWAY);
  -- The rounding modes the aligned mult_add cases name.
  constant C_ALIGNED_ROUNDS  : t_int_list := (C_LM_ROUND_EVEN, C_LM_CEIL, C_LM_TRUNC_ZERO);

  -- The rounding modes the mult cases name.
  constant C_MULT_ROUNDS : t_int_list := (C_LM_TRUNC, C_LM_ROUND);

  function f_case(entity_id, aw, abp, at, bw, bbp, bt, cw, cbp,
                  nw, nbp, nt, rnd, ovf, dir : integer) return t_case is
  begin
    return (entity_id, aw, abp, at, bw, bbp, bt, cw, cbp, nw, nbp, nt, rnd, ovf, dir);
  end function;

  -- The cases, in canonical order, padded with C_NO_CASE.
  function f_enumerate return t_case_array is
    variable v  : t_case_array(0 to C_MAX_CASES - 1) := (others => C_NO_CASE);
    variable n  : integer := 0;
    variable nt : integer;
  begin
    -- add_sub (54,4) +/- (54,4) -> (54,2)
    for arith in C_MODE_LO to C_MODE_HI loop
      if C_REQUIRED_ARITHS(arith) then
        for rnd in C_MODE_LO to C_MODE_HI loop
          if C_REQUIRED_ROUNDS(rnd) then
            for ovf in C_MODE_LO to C_MODE_HI loop
              if C_REQUIRED_OVFS(ovf) then
                for dir in C_LM_ADD to C_LM_SUB loop
                  v(n) := f_case(E_ADD_SUB, 54, 4, arith, 54, 4, arith, 0, 0,
                                 54, 2, arith, rnd, ovf, dir);
                  n := n + 1;
                end loop;
              end if;
            end loop;
          end if;
        end loop;
      end if;
    end loop;
    -- format on the wide geometries
    for g in C_FORMAT_GEOMETRIES'range loop
      for arith in C_MODE_LO to C_MODE_HI loop
        if C_REQUIRED_ARITHS(arith) then
          for rnd in C_MODE_LO to C_MODE_HI loop
            if C_REQUIRED_ROUNDS(rnd) then
              for ovf in C_MODE_LO to C_MODE_HI loop
                if C_REQUIRED_OVFS(ovf) then
                  v(n) := f_case(E_FORMAT, C_FORMAT_GEOMETRIES(g).ow, C_FORMAT_GEOMETRIES(g).obp,
                                 arith, 0, 0, 0, 0, 0, C_FORMAT_GEOMETRIES(g).nw,
                                 C_FORMAT_GEOMETRIES(g).nbp, arith, rnd, ovf, 0);
                  n := n + 1;
                end if;
              end loop;
            end if;
          end loop;
        end if;
      end loop;
    end loop;
    -- mult (30,28) x (30,28) -> (32,28) and -> (60,56)
    for at in C_MODE_LO to C_MODE_HI loop
      if C_REQUIRED_ARITHS(at) then
        for bt in C_MODE_LO to C_MODE_HI loop
          if C_REQUIRED_ARITHS(bt) then
            if at = C_LM_UNSIGNED and bt = C_LM_UNSIGNED then
              nt := C_LM_UNSIGNED;
            else
              nt := C_LM_SIGNED;
            end if;
            for r in C_MULT_ROUNDS'range loop
              for ovf in C_MODE_LO to C_MODE_HI loop
                if C_REQUIRED_OVFS(ovf) then
                  v(n) := f_case(E_MULT, 30, 28, at, 30, 28, bt, 0, 0, 32, 28, nt,
                                 C_MULT_ROUNDS(r), ovf, 0);
                  n := n + 1;
                end if;
              end loop;
            end loop;
            v(n) := f_case(E_MULT, 30, 28, at, 30, 28, bt, 0, 0, 60, 56, nt,
                           C_LM_TRUNC, C_LM_WRAP, 0);
            n := n + 1;
          end if;
        end loop;
      end if;
    end loop;
    -- mult Q1.31 x Q1.31 -> Q1.31
    for r in C_MULT_ROUNDS'range loop
      for ovf in C_MODE_LO to C_MODE_HI loop
        if C_REQUIRED_OVFS(ovf) then
          v(n) := f_case(E_MULT, 32, 31, C_LM_SIGNED, 32, 31, C_LM_SIGNED, 0, 0,
                         32, 31, C_LM_SIGNED, C_MULT_ROUNDS(r), ovf, 0);
          n := n + 1;
        end if;
      end loop;
    end loop;
    -- mult_add (24,12) x (24,12), the addend's binary point below and above the
    -- product's
    for arith in C_MODE_LO to C_MODE_HI loop
      if C_REQUIRED_ARITHS(arith) then
        for g in C_MULT_ADD_GEOMETRIES'range loop
          for r in C_MULT_ADD_ROUNDS'range loop
            for ovf in C_MODE_LO to C_MODE_HI loop
              if C_REQUIRED_OVFS(ovf) then
                for dir in C_LM_ADD to C_LM_SUB loop
                  v(n) := f_case(E_MULT_ADD, 24, 12, arith, 24, 12, arith,
                                 C_MULT_ADD_GEOMETRIES(g).ow, C_MULT_ADD_GEOMETRIES(g).obp,
                                 C_MULT_ADD_GEOMETRIES(g).nw, C_MULT_ADD_GEOMETRIES(g).nbp,
                                 arith, C_MULT_ADD_ROUNDS(r), ovf, dir);
                  n := n + 1;
                end loop;
              end if;
            end loop;
          end loop;
        end loop;
      end if;
    end loop;
    -- mult_add (32,31) x (32,31) +/- (64,62) -> (32,31)
    for arith in C_MODE_LO to C_MODE_HI loop
      if C_REQUIRED_ARITHS(arith) then
        for r in C_ALIGNED_ROUNDS'range loop
          for ovf in C_MODE_LO to C_MODE_HI loop
            if C_REQUIRED_OVFS(ovf) then
              for dir in C_LM_ADD to C_LM_SUB loop
                v(n) := f_case(E_MULT_ADD, 32, 31, arith, 32, 31, arith, 64, 62,
                               32, 31, arith, C_ALIGNED_ROUNDS(r), ovf, dir);
                n := n + 1;
              end loop;
            end if;
          end loop;
        end loop;
      end if;
    end loop;
    return v;
  end function;

  function f_used(cases : t_case_array) return integer is
  begin
    for i in cases'range loop
      if cases(i).entity_id < 0 then
        return i - cases'low;
      end if;
    end loop;
    return cases'length;
  end function;

  constant C_ALL_CASES : t_case_array(0 to C_MAX_CASES - 1) := f_enumerate;
  constant C_N_CASES   : integer := f_used(C_ALL_CASES);
  constant C_CASES     : t_case_array(0 to C_N_CASES - 1) := C_ALL_CASES(0 to C_N_CASES - 1);

  function f_key(c : t_case) return t_key is
  begin
    return (c.entity_id, c.aw, c.abp, c.at, c.bw, c.bbp, c.bt, c.cw, c.cbp,
            c.nw, c.nbp, c.nt, c.rnd, c.ovf, c.dir);
  end function;

  -- The canonical order of the cases: the key, compared field by field.
  function f_case_follows(cur, prev : t_case) return boolean is
    constant C_CUR  : t_key := f_key(cur);
    constant C_PREV : t_key := f_key(prev);
  begin
    for i in 1 to C_KEY_LEN loop
      if C_CUR(i) /= C_PREV(i) then
        return C_CUR(i) > C_PREV(i);
      end if;
    end loop;
    return false;
  end function;

  function f_key_image(c : t_case) return string is
    constant C_K : t_key := f_key(c);
    variable l   : line;
  begin
    for i in 1 to C_KEY_LEN loop
      if i > 1 then
        write(l, ' ');
      end if;
      write(l, integer'image(C_K(i)));
    end loop;
    return l.all;
  end function;

  function f_arith_tag(t : integer) return string is
  begin
    if t = C_LM_SIGNED then
      return "S";
    elsif t = C_LM_UNSIGNED then
      return "U";
    end if;
    return "type" & integer'image(t);
  end function;

  function f_format_image(w, bp : integer) return string is
  begin
    return "(" & integer'image(w) & "," & integer'image(bp) & ")";
  end function;

  function f_direction_sign(dir : integer) return string is
  begin
    if dir = C_LM_ADD then
      return "+";
    elsif dir = C_LM_SUB then
      return "-";
    end if;
    return " direction" & integer'image(dir) & " ";
  end function;

  function f_modes_image(c : t_case) return string is
  begin
    return "rounding=" & integer'image(c.rnd) & " overflow=" & integer'image(c.ovf);
  end function;

  function f_case_image(c : t_case) return string is
  begin
    case c.entity_id is
      when E_ADD_SUB =>
        return "add_sub " & f_format_image(c.aw, c.abp) & f_direction_sign(c.dir)
             & f_format_image(c.bw, c.bbp) & "->" & f_format_image(c.nw, c.nbp) & " "
             & f_arith_tag(c.at) & " " & f_modes_image(c);
      when E_FORMAT =>
        return "format " & f_format_image(c.aw, c.abp) & "->" & f_format_image(c.nw, c.nbp)
             & " " & f_arith_tag(c.at) & " " & f_modes_image(c);
      when E_MULT =>
        return "mult " & f_format_image(c.aw, c.abp) & f_arith_tag(c.at) & "x"
             & f_format_image(c.bw, c.bbp) & f_arith_tag(c.bt) & "->"
             & f_format_image(c.nw, c.nbp) & f_arith_tag(c.nt) & " " & f_modes_image(c);
      when E_MULT_ADD =>
        return "mult_add " & f_format_image(c.aw, c.abp) & "x" & f_format_image(c.bw, c.bbp)
             & f_direction_sign(c.dir) & f_format_image(c.cw, c.cbp) & "->"
             & f_format_image(c.nw, c.nbp) & " " & f_arith_tag(c.at) & " " & f_modes_image(c);
      when others =>
        return "entity " & integer'image(c.entity_id);
    end case;
  end function;

  function f_is_q131(c : t_case) return boolean is
  begin
    return c.entity_id = E_MULT and c.aw = 32 and c.abp = 31 and c.bw = 32 and c.bbp = 31;
  end function;

  -- W1: which edges a case has ...
  function f_case_edge_applies(c : t_case; id : integer) return boolean is
    variable flags : t_edge_flags;
  begin
    case c.entity_id is
      when E_FORMAT =>
        if id < 0 or id >= C_EDGES then
          return false;
        end if;
        flags := f_edge_applies(c.aw, c.abp, c.nw, c.nbp);
        return flags(id);
      when E_MULT_ADD =>
        return id >= 0 and id < C_CANCEL_EDGE + 3;
      when E_MULT =>
        if id >= 0 and id < C_CORNERS ** 2 then
          return true;
        end if;
        return (id = 36 or id = 37) and f_is_q131(c);
      when others =>
        if id >= 0 and id < C_CORNERS ** 2 then
          return true;
        end if;
        if id >= 36 and id <= 43 then
          flags := f_edge_applies(c.aw, c.abp, c.nw, c.nbp);
          return flags(id - 30);
        end if;
        return false;
    end case;
  end function;

  function f_case_edge_count(c : t_case) return integer is
    variable v : integer := 0;
  begin
    for id in 0 to C_MAX_EDGES - 1 loop
      if f_case_edge_applies(c, id) then
        v := v + 1;
      end if;
    end loop;
    return v;
  end function;

  -- The operands of the three edges that cancel a product.
  function f_cancelling_operands(c : t_case; id : integer) return t_operands is
    constant C_SHIFT : integer := c.cbp - c.abp - c.bbp;
    variable v       : t_operands;
    variable product : t_word;
    variable addend  : t_word;
  begin
    v(1) := shift_left(to_unsigned(1, C_MAX_W), c.aw - 2);
    v(2) := f_corner(c.bw, 4);
    product := resize(v(1) * v(2), C_MAX_W);
    if C_SHIFT >= 0 then
      addend := shift_left(product, C_SHIFT);
    else
      addend := shift_right(product, -C_SHIFT);
      assert shift_left(addend, -C_SHIFT) = product
        report "tb_wide_entities: " & f_case_image(c) & ": the addend's format cannot hold"
             & " the product it must cancel"
        severity failure;
    end if;
    if id = C_CANCEL_EDGE + 1 then
      addend := addend + 1;
    elsif id = C_CANCEL_EDGE + 2 then
      addend := addend - 1;
    end if;
    if c.dir = C_LM_ADD then
      addend := not addend + 1;
    end if;
    v(3) := addend and f_mask(c.cw);
    return v;
  end function;

  -- ... the operands of each, from the case alone ...
  function f_case_edge(c : t_case; id : integer) return t_operands is
    variable v      : t_operands := (others => (others => '0'));
    variable values : t_edge_values;
  begin
    case c.entity_id is
      when E_FORMAT =>
        values := f_edge_values(c.aw, c.abp, c.nw, c.nbp);
        v(1) := values(id);
      when E_MULT_ADD =>
        if id >= C_CANCEL_EDGE then
          return f_cancelling_operands(c, id);
        end if;
        v(1) := f_corner(c.aw, id / 36);
        v(2) := f_corner(c.bw, (id / 6) mod 6);
        v(3) := f_corner(c.cw, id mod 6);
      when others =>
        if id < C_CORNERS ** 2 then
          v(1) := f_corner(c.aw, id / 6);
          v(2) := f_corner(c.bw, id mod 6);
        elsif c.entity_id = E_MULT then
          if id = 36 then
            v(1) := to_unsigned(C_Q131_TRUNC_A, C_MAX_W);
            v(2) := to_unsigned(C_Q131_TRUNC_B, C_MAX_W);
          else
            v(1) := to_unsigned(C_Q131_ROUND_A, C_MAX_W);
            v(2) := to_unsigned(C_Q131_ROUND_B, C_MAX_W);
          end if;
        else
          values := f_edge_values(c.aw, c.abp, c.nw, c.nbp);
          v(1) := values(id - 30);
        end if;
    end case;
    return v;
  end function;

  -- ... and its name.
  function f_case_edge_name(c : t_case; id : integer) return string is
  begin
    case c.entity_id is
      when E_FORMAT =>
        return f_edge_name(id);
      when E_MULT_ADD =>
        case id is
          when C_CANCEL_EDGE     => return "cancel";
          when C_CANCEL_EDGE + 1 => return "cancel_past";
          when C_CANCEL_EDGE + 2 => return "cancel_short";
          when others            => null;
        end case;
        return "(" & f_edge_name(id / 36) & "," & f_edge_name((id / 6) mod 6) & ","
             & f_edge_name(id mod 6) & ")";
      when others =>
        if id < C_CORNERS ** 2 then
          return "(" & f_edge_name(id / 6) & "," & f_edge_name(id mod 6) & ")";
        elsif c.entity_id = E_MULT then
          if id = 36 then
            return "q131_trunc_pair";
          end if;
          return "q131_round_pair";
        end if;
        return "(" & f_edge_name(id - 30) & ",zero)";
    end case;
  end function;

  function f_latency(c : t_case) return natural is
  begin
    case c.entity_id is
      when E_ADD_SUB => return f_lm_fi_add_sub_latency(C_ADD_SUB_INPUT, C_ADD_SUB_OUTPUT);
      when E_FORMAT  => return f_lm_fi_format_latency(C_FORMAT_STAGES);
      when E_MULT    => return f_lm_fi_mult_latency(C_MULT_STAGES);
      when others    => return f_lm_fi_mult_add_latency(C_MULT_ADD_STAGES);
    end case;
  end function;

  function f_operands_image(v : t_operands) return string is
  begin
    return "0x" & to_hstring(v(1)) & " 0x" & to_hstring(v(2)) & " 0x" & to_hstring(v(3));
  end function;

  subtype t_slv_word is std_logic_vector(C_MAX_W - 1 downto 0);
  type t_slv_word_array is array (0 to C_N_CASES - 1) of t_slv_word;

  signal s_op1 : t_slv_word_array := (others => (others => '0'));
  signal s_op2 : t_slv_word_array := (others => (others => '0'));
  signal s_op3 : t_slv_word_array := (others => (others => '0'));
  signal s_out : t_slv_word_array := (others => (others => '0'));
  signal s_clk : std_logic_vector(0 to C_N_CASES - 1) := (others => '0');

begin

  -- One instance per case, each on a clock of its own.
  gen_case : for i in 0 to C_N_CASES - 1 generate
    constant C : t_case := C_CASES(i);
  begin

    gen_add_sub : if C.entity_id = E_ADD_SUB generate
      inst_dut : entity lm_math_fi_lib.lm_math_fi_add_sub
        generic map(
          g_direction       => C.dir,
          g_representation  => C.at,
          g_pipeline_input  => C_ADD_SUB_INPUT,
          g_pipeline_output => C_ADD_SUB_OUTPUT,
          g_din1_w          => C.aw,
          g_din1_binpnt     => C.abp,
          g_din2_w          => C.bw,
          g_din2_binpnt     => C.bbp,
          g_dout_w          => C.nw,
          g_dout_binpnt     => C.nbp,
          g_round_mode      => C.rnd,
          g_overflow        => C.ovf
          )
        port map(
          clk_i     => s_clk(i),
          ce_i      => '1',
          sel_add_i => '1',
          din1_i    => s_op1(i)(C.aw - 1 downto 0),
          din2_i    => s_op2(i)(C.bw - 1 downto 0),
          dout_o    => s_out(i)(C.nw - 1 downto 0)
          );
    end generate gen_add_sub;

    gen_format : if C.entity_id = E_FORMAT generate
      inst_dut : entity lm_math_fi_lib.lm_math_fi_format
        generic map(
          g_din_w          => C.aw,
          g_din_binpnt     => C.abp,
          g_dout_w         => C.nw,
          g_dout_binpnt    => C.nbp,
          g_pipe_stages    => C_FORMAT_STAGES,
          g_round_mode     => C.rnd,
          g_overflow       => C.ovf,
          g_representation => C.at
          )
        port map(
          clk_i  => s_clk(i),
          ce_i   => '1',
          din_i  => s_op1(i)(C.aw - 1 downto 0),
          dout_o => s_out(i)(C.nw - 1 downto 0)
          );
    end generate gen_format;

    gen_mult : if C.entity_id = E_MULT generate
      inst_dut : entity lm_math_fi_lib.lm_math_fi_mult
        generic map(
          g_din_a_w      => C.aw,
          g_din_a_binpnt => C.abp,
          g_din_b_w      => C.bw,
          g_din_b_binpnt => C.bbp,
          g_dout_w       => C.nw,
          g_dout_binpnt  => C.nbp,
          g_round_mode   => C.rnd,
          g_din_a_type   => C.at,
          g_din_b_type   => C.bt,
          g_dout_type    => C.nt,
          g_overflow     => C.ovf,
          g_pipe_stages  => C_MULT_STAGES
          )
        port map(
          clk_i  => s_clk(i),
          ce_i   => '1',
          din1_i => s_op1(i)(C.aw - 1 downto 0),
          din2_i => s_op2(i)(C.bw - 1 downto 0),
          dout_o => s_out(i)(C.nw - 1 downto 0)
          );
    end generate gen_mult;

    gen_mult_add : if C.entity_id = E_MULT_ADD generate
      inst_dut : entity lm_math_fi_lib.lm_math_fi_mult_add
        generic map(
          g_din_a_w        => C.aw,
          g_din_a_binpnt   => C.abp,
          g_din_b_w        => C.bw,
          g_din_b_binpnt   => C.bbp,
          g_din_c_w        => C.cw,
          g_din_c_binpnt   => C.cbp,
          g_dout_w         => C.nw,
          g_dout_binpnt    => C.nbp,
          g_add_sub        => C.dir,
          g_round_mode     => C.rnd,
          g_representation => C.at,
          g_overflow       => C.ovf,
          g_pipe_stages    => C_MULT_ADD_STAGES
          )
        port map(
          clk_i  => s_clk(i),
          ce_i   => '1',
          din1_i => s_op1(i)(C.aw - 1 downto 0),
          din2_i => s_op2(i)(C.bw - 1 downto 0),
          din3_i => s_op3(i)(C.cw - 1 downto 0),
          dout_o => s_out(i)(C.nw - 1 downto 0)
          );
    end generate gen_mult_add;

  end generate gen_case;

  proc_main : process
    type t_edge_counts is array (0 to C_MAX_EDGES - 1) of integer;
    type t_state is record
      declared      : integer;
      rows          : integer;
      edges         : integer;        -- the edges the case has
      edge_rows     : t_edge_counts;  -- per edge, the rows that carried it
      have_prev     : boolean;
      prev_kind     : integer;
      prev_index    : integer;
      disorder      : boolean;
      bad_kind      : integer;
      bad_index     : integer;
      bad_prev_kind : integer;
      bad_prev_index : integer;
      wrong_edges   : integer;        -- edge rows whose operands are not the edge's
      stream_start  : t_word;         -- the stream just before this case's first sample
      stream_pos    : integer;        -- the sample stream_state was drawn for, -1 before any
      stream_state  : t_word;
      wrong_samples : integer;        -- sample rows whose operands are not the sample's
    end record;
    type t_state_array is array (0 to C_N_CASES - 1) of t_state;

    file     f_vec      : text;
    variable v_stat     : file_open_status;
    variable v_line     : line;
    variable v_char     : character;

    variable v_state      : t_state_array;
    variable v_case_count : integer := 0;
    variable v_declared   : integer := -1;
    variable v_directive  : integer;
    variable v_position   : integer;
    variable v_decl       : t_case;
    variable v_count      : integer;
    variable v_stated     : t_word;
    variable v_first_seed : t_word := (others => '0');
    variable v_seed_count : integer := 0;
    variable v_next_start : t_word := f_advance(C_SEED, C_WARMUP);
    variable v_line_no    : integer := 0;

    variable v_case     : integer;
    variable v_kind     : integer;
    variable v_index    : integer;
    variable v_c        : t_case;
    variable v_op       : t_operands;
    variable v_want     : t_operands;
    variable v_expected : t_word;
    variable v_s        : t_word;
    variable v_act      : t_slv_word;
    variable v_exp      : t_slv_word;
    variable v_follows  : boolean;

    variable v_checked  : integer := 0;
    variable v_short    : integer := 0;
    variable v_failed   : integer;
    variable v_absent   : integer;
    variable v_product  : integer;
    variable v_per_entity : t_int_list(E_ADD_SUB to E_MULT_ADD) := (others => 0);

    impure function f_where return string is
    begin
      return "tb_wide_entities: line " & integer'image(v_line_no) & ": ";
    end function;

    function f_case_label(position : integer) return string is
    begin
      return "case " & integer'image(position) & " " & f_case_image(C_CASES(position));
    end function;

    function f_input_image(c : t_case; kind, index : integer) return string is
    begin
      if kind = 0 then
        return "edge '" & f_case_edge_name(c, index) & "'";
      end if;
      return "sample " & integer'image(index);
    end function;

    function f_row_image(kind, index : integer) return string is
    begin
      return "(kind=" & integer'image(kind) & ", index=" & integer'image(index) & ")";
    end function;
  begin
    assert not C_REQUIRED_ARITHS(C_MODE_LO) and not C_REQUIRED_ARITHS(C_MODE_HI)
       and not C_REQUIRED_ROUNDS(C_MODE_LO) and not C_REQUIRED_ROUNDS(C_MODE_HI)
       and not C_REQUIRED_OVFS(C_MODE_LO) and not C_REQUIRED_OVFS(C_MODE_HI)
      report "tb_wide_entities: a signedness or mode the package accepts sits at the"
           & " edge of the window this testbench sweeps (" & integer'image(C_MODE_LO)
           & " to " & integer'image(C_MODE_HI) & "); widen C_MODE_LO/C_MODE_HI"
      severity failure;
    assert f_mode_count(C_REQUIRED_ARITHS) > 0 and f_mode_count(C_REQUIRED_ROUNDS) > 0
       and f_mode_count(C_REQUIRED_OVFS) > 0
      report "tb_wide_entities: the package accepts no signedness, no rounding mode or"
           & " no overflow mode in the swept window, so the requirements would be vacuous"
      severity failure;
    -- The canonical order is this bench's; its own list must be in it.
    for i in 1 to C_N_CASES - 1 loop
      assert f_case_follows(C_CASES(i), C_CASES(i - 1))
        report "tb_wide_entities: this bench lists case " & integer'image(i) & " "
             & f_case_image(C_CASES(i)) & " after " & f_case_image(C_CASES(i - 1))
             & ", out of its own canonical order"
        severity failure;
    end loop;

    file_open(v_stat, f_vec, g_vector_file, read_mode);
    assert v_stat = open_ok
      report "tb_wide_entities: cannot open vector file '" & g_vector_file & "'"
      severity failure;

    while not endfile(f_vec) loop
      readline(f_vec, v_line);
      v_line_no := v_line_no + 1;
      if v_line'length = 0 then
        next;
      end if;

      if v_line(v_line'left) = '#' then
        if v_line'length < 2 or v_line(v_line'left + 1) /= '!' then
          next;
        end if;
        read(v_line, v_char);
        read(v_line, v_char);
        read_field(v_line, v_directive, f_where, "manifest directive");
        if v_directive = 0 then
          read_field(v_line, v_declared, f_where, "manifest total");
          expect_end(v_line, f_where, "the manifest total");
        elsif v_directive = 1 then
          read_field(v_line, v_position,       f_where, "case position");
          read_field(v_line, v_decl.entity_id, f_where, "case entity");
          read_field(v_line, v_decl.aw,        f_where, "case a_w");
          read_field(v_line, v_decl.abp,       f_where, "case a_bp");
          read_field(v_line, v_decl.at,        f_where, "case a_type");
          read_field(v_line, v_decl.bw,        f_where, "case b_w");
          read_field(v_line, v_decl.bbp,       f_where, "case b_bp");
          read_field(v_line, v_decl.bt,        f_where, "case b_type");
          read_field(v_line, v_decl.cw,        f_where, "case c_w");
          read_field(v_line, v_decl.cbp,       f_where, "case c_bp");
          read_field(v_line, v_decl.nw,        f_where, "case n_w");
          read_field(v_line, v_decl.nbp,       f_where, "case n_bp");
          read_field(v_line, v_decl.nt,        f_where, "case n_type");
          read_field(v_line, v_decl.rnd,       f_where, "case rounding");
          read_field(v_line, v_decl.ovf,       f_where, "case overflow");
          read_field(v_line, v_decl.dir,       f_where, "case direction");
          read_field(v_line, v_count,          f_where, "case count");
          expect_end(v_line, f_where, "the case count");
          -- W3: the file declares this bench's cases, each at its position
          -- in this bench's canonical order, so that the order, and with it
          -- the block of the stream each case receives, is this bench's.
          assert v_case_count < C_N_CASES
            report f_where & "the vector file declares a case beyond this bench's "
                 & integer'image(C_N_CASES) & ": " & f_key_image(v_decl)
            severity failure;
          assert v_position = v_case_count
            report f_where & "the vector file declares case " & integer'image(v_position)
                 & " as its declaration number " & integer'image(v_case_count)
                 & "; cases are declared in canonical order, each at its position"
            severity failure;
          assert f_key(v_decl) = f_key(C_CASES(v_case_count))
            report f_where & "the vector file declares case " & integer'image(v_case_count)
                 & " as " & f_key_image(v_decl) & ", but this bench's case "
                 & integer'image(v_case_count) & " in its canonical order is "
                 & f_key_image(C_CASES(v_case_count)) & " ("
                 & f_case_image(C_CASES(v_case_count)) & ")"
            severity failure;
          v_state(v_case_count).declared      := v_count;
          v_state(v_case_count).rows          := 0;
          v_state(v_case_count).edges         := f_case_edge_count(C_CASES(v_case_count));
          v_state(v_case_count).edge_rows     := (others => 0);
          v_state(v_case_count).have_prev     := false;
          v_state(v_case_count).disorder      := false;
          v_state(v_case_count).wrong_edges   := 0;
          v_state(v_case_count).wrong_samples := 0;
          -- W2: the one stream reaches this case after every sample of the
          -- cases before it in the canonical order.
          v_state(v_case_count).stream_start  := v_next_start;
          v_state(v_case_count).stream_state  := v_next_start;
          v_state(v_case_count).stream_pos    := -1;
          v_next_start := f_advance(v_next_start, C_SAMPLES * C_OPERANDS);
          v_case_count := v_case_count + 1;
        elsif v_directive = 2 then
          read_hex(v_line, v_stated, f_where, "the stated sample seed");
          expect_end(v_line, f_where, "the stated sample seed");
          assert v_seed_count = 0
            report f_where & "the vector file states the sample seed a second time, as 0x"
                 & to_hstring(v_stated) & ", after 0x" & to_hstring(v_first_seed)
                 & "; the seed is this bench's constant 0x" & to_hstring(C_SEED)
                 & ", and a file states it exactly once"
            severity failure;
          assert v_stated = C_SEED
            report f_where & "the vector file states the sample seed 0x"
                 & to_hstring(v_stated) & ", but this bench samples from its own seed 0x"
                 & to_hstring(C_SEED)
            severity failure;
          v_first_seed := v_stated;
          v_seed_count := v_seed_count + 1;
        else
          report f_where & "unknown manifest directive " & integer'image(v_directive)
            severity failure;
        end if;
        next;
      end if;

      assert v_declared >= 0 and v_case_count > 0
        report f_where & "the vector file carries vectors before its manifest, so its"
             & " coverage cannot be trusted"
        severity failure;

      read_field(v_line, v_case,  f_where, "case");
      read_field(v_line, v_kind,  f_where, "kind");
      read_field(v_line, v_index, f_where, "index");
      read_hex(v_line, v_op(1),    f_where, "operand a");
      read_hex(v_line, v_op(2),    f_where, "operand b");
      read_hex(v_line, v_op(3),    f_where, "operand c");
      read_hex(v_line, v_expected, f_where, "expected");
      expect_end(v_line, f_where, "the expected value");

      assert v_case >= 0 and v_case < v_case_count
        report f_where & "a vector names case " & integer'image(v_case)
             & ", which the manifest has not declared"
        severity failure;
      v_c := C_CASES(v_case);
      assert (v_kind = 0 and f_case_edge_applies(v_c, v_index))
          or (v_kind = 1 and v_index >= 0 and v_index < C_SAMPLES)
        report f_where & "a vector for " & f_case_label(v_case) & " has kind "
             & integer'image(v_kind) & " and index " & integer'image(v_index)
             & ", which is neither an edge of the case (kind 0) nor a sample number"
             & " (kind 1, 0 to " & integer'image(C_SAMPLES - 1) & ")"
        severity failure;
      assert (v_op(1) and not f_mask(v_c.aw)) = 0 and (v_op(2) and not f_mask(v_c.bw)) = 0
         and (v_op(3) and not f_mask(v_c.cw)) = 0
         and (v_expected and not f_mask(v_c.nw)) = 0
        report f_where & "a vector for " & f_case_label(v_case) & " sets bits above an"
             & " operand's width or the result's; an operand the entity does not have"
             & " is zero"
        severity failure;

      -- W1 and W2: the operands must be the ones this bench computes for the row.
      if v_kind = 0 then
        v_want := f_case_edge(v_c, v_index);
        v_state(v_case).edge_rows(v_index) := v_state(v_case).edge_rows(v_index) + 1;
        if v_op /= v_want then
          v_state(v_case).wrong_edges := v_state(v_case).wrong_edges + 1;
          if v_state(v_case).wrong_edges = 1 then
            report "tb_wide_entities: " & f_case_label(v_case) & " edge '"
                 & f_case_edge_name(v_c, v_index) & "': file operands "
                 & f_operands_image(v_op) & ", the edge is " & f_operands_image(v_want)
              severity note;
          end if;
        end if;
      else
        -- Forward along the stream from the last sample drawn for this case;
        -- from its start again only if the rows went backwards, which W4
        -- reports.
        if v_index <= v_state(v_case).stream_pos then
          v_state(v_case).stream_state := v_state(v_case).stream_start;
          v_state(v_case).stream_pos   := -1;
        end if;
        v_s := f_advance(v_state(v_case).stream_state,
                         (v_index - v_state(v_case).stream_pos - 1) * C_OPERANDS);
        for j in 1 to C_OPERANDS loop
          v_s := f_xorshift64(v_s);
          v_want(j) := v_s;
        end loop;
        v_state(v_case).stream_state := v_s;
        v_state(v_case).stream_pos   := v_index;
        v_want(1) := v_want(1) and f_mask(v_c.aw);
        v_want(2) := v_want(2) and f_mask(v_c.bw);
        v_want(3) := v_want(3) and f_mask(v_c.cw);
        if v_op /= v_want then
          v_state(v_case).wrong_samples := v_state(v_case).wrong_samples + 1;
          if v_state(v_case).wrong_samples = 1 then
            report "tb_wide_entities: " & f_case_label(v_case) & " sample "
                 & integer'image(v_index) & ": file operands " & f_operands_image(v_op)
                 & ", seeded sequence " & f_operands_image(v_want)
              severity note;
          end if;
        end if;
      end if;

      -- W4: canonical order within the case, first violation kept.
      if v_state(v_case).have_prev and not v_state(v_case).disorder then
        if v_kind /= v_state(v_case).prev_kind then
          v_follows := v_kind > v_state(v_case).prev_kind;
        else
          v_follows := v_index > v_state(v_case).prev_index;
        end if;
        if not v_follows then
          v_state(v_case).disorder       := true;
          v_state(v_case).bad_kind       := v_kind;
          v_state(v_case).bad_index      := v_index;
          v_state(v_case).bad_prev_kind  := v_state(v_case).prev_kind;
          v_state(v_case).bad_prev_index := v_state(v_case).prev_index;
        end if;
      end if;
      v_state(v_case).have_prev  := true;
      v_state(v_case).prev_kind  := v_kind;
      v_state(v_case).prev_index := v_index;
      v_state(v_case).rows       := v_state(v_case).rows + 1;

      -- Apply the row to the case's instance alone and hold it.
      s_op1(v_case) <= std_logic_vector(v_op(1));
      s_op2(v_case) <= std_logic_vector(v_op(2));
      s_op3(v_case) <= std_logic_vector(v_op(3));
      wait for 1 ns;
      for t in 1 to f_latency(v_c) + 2 loop
        s_clk(v_case) <= '1';
        wait for 1 ns;
        s_clk(v_case) <= '0';
        wait for 1 ns;
      end loop;
      v_act := s_out(v_case);
      v_exp := std_logic_vector(v_expected);
      v_checked := v_checked + 1;
      assert v_act(v_c.nw - 1 downto 0) = v_exp(v_c.nw - 1 downto 0)
        report "tb_wide_entities: MISMATCH " & f_case_label(v_case) & " "
             & f_input_image(v_c, v_kind, v_index) & " operands=" & f_operands_image(v_op)
             & " expected=0x" & to_hstring(v_exp(v_c.nw - 1 downto 0))
             & " actual=0x" & to_hstring(v_act(v_c.nw - 1 downto 0))
        severity error;
    end loop;

    file_close(f_vec);

    -- Manifest consistency ---------------------------------------------------
    assert v_seed_count = 1
      report "tb_wide_entities: the vector file does not state the sample seed;"
           & " it must state this bench's seed 0x" & to_hstring(C_SEED)
           & " exactly once, as '#! 2 " & to_hstring(C_SEED) & "'"
      severity failure;
    assert v_declared >= 0
      report "tb_wide_entities: the vector file lacks its total, so its coverage"
           & " cannot be trusted"
      severity failure;
    assert v_checked = v_declared
      report "tb_wide_entities: consumed " & integer'image(v_checked)
           & " vectors but the manifest declares " & integer'image(v_declared)
           & "; the vector file has been truncated or padded"
      severity failure;
    for c in 0 to v_case_count - 1 loop
      if v_state(c).rows /= v_state(c).declared then
        v_short := v_short + 1;
        report "tb_wide_entities: " & f_case_label(c) & " declares "
             & integer'image(v_state(c).declared) & " rows but "
             & integer'image(v_state(c).rows) & " were present"
          severity note;
      end if;
    end loop;
    assert v_short = 0
      report "tb_wide_entities: " & integer'image(v_short)
           & " cases do not carry the number of rows the manifest declares"
      severity failure;

    -- W3: every case of this bench declared ---------------------------------
    if v_case_count < C_N_CASES then
      report "tb_wide_entities: the first case the vector file does not declare is "
           & f_case_label(v_case_count)
        severity note;
    end if;
    assert v_case_count = C_N_CASES
      report "tb_wide_entities: W3 fails: the vector file declares "
           & integer'image(v_case_count) & " of this bench's " & integer'image(C_N_CASES)
           & " cases"
      severity failure;

    -- W1: every edge of every case, with its operands -------------------------
    v_failed := 0;
    for c in 0 to v_case_count - 1 loop
      v_absent := 0;
      for id in 0 to C_MAX_EDGES - 1 loop
        if f_case_edge_applies(C_CASES(c), id) and v_state(c).edge_rows(id) = 0 then
          v_absent := v_absent + 1;
          report "tb_wide_entities: " & f_case_label(c) & ": edge '"
               & f_case_edge_name(C_CASES(c), id) & "' absent"
            severity note;
        end if;
      end loop;
      if v_absent > 0 then
        v_failed := v_failed + 1;
      end if;
      if v_state(c).wrong_edges > 0 then
        v_failed := v_failed + 1;
        report "tb_wide_entities: " & f_case_label(c) & ": "
             & integer'image(v_state(c).wrong_edges)
             & " edge rows do not carry the edge's operands; the first is noted above"
          severity note;
      end if;
    end loop;
    assert v_failed = 0
      report "tb_wide_entities: W1 fails: " & integer'image(v_failed)
           & " edge shortfalls; every edge of a case must appear, with its operands"
      severity failure;

    -- W2: every sample from the seeded sequence ------------------------------
    v_failed := 0;
    for c in 0 to v_case_count - 1 loop
      if v_state(c).wrong_samples > 0 then
        v_failed := v_failed + 1;
        report "tb_wide_entities: " & f_case_label(c) & ": "
             & integer'image(v_state(c).wrong_samples)
             & " sample rows do not follow the seeded sequence; the first is noted above"
          severity note;
      end if;
    end loop;
    assert v_failed = 0
      report "tb_wide_entities: W2 fails: " & integer'image(v_failed)
           & " cases carry samples that are not the seeded sequence"
      severity failure;

    -- W4: canonical order, then the count -----------------------------------
    v_failed := 0;
    for c in 0 to v_case_count - 1 loop
      if v_state(c).disorder then
        v_failed := v_failed + 1;
        report "tb_wide_entities: " & f_case_label(c) & " row "
             & f_row_image(v_state(c).bad_kind, v_state(c).bad_index)
             & " does not follow its predecessor "
             & f_row_image(v_state(c).bad_prev_kind, v_state(c).bad_prev_index)
             & " in the canonical order"
          severity note;
      end if;
    end loop;
    assert v_failed = 0
      report "tb_wide_entities: W4 fails: " & integer'image(v_failed)
           & " cases carry a row out of the canonical order (kind, index)"
      severity failure;
    v_failed := 0;
    for c in 0 to v_case_count - 1 loop
      v_product := v_state(c).edges + C_SAMPLES;
      if v_state(c).rows /= v_product then
        v_failed := v_failed + 1;
        report "tb_wide_entities: " & f_case_label(c) & " carries "
             & integer'image(v_state(c).rows) & " rows, but "
             & integer'image(v_state(c).edges) & " edges + "
             & integer'image(C_SAMPLES) & " samples is " & integer'image(v_product)
          severity note;
      end if;
    end loop;
    assert v_failed = 0
      report "tb_wide_entities: W4 fails: " & integer'image(v_failed)
           & " cases do not carry exactly the rows their edges and samples imply"
      severity failure;

    for c in 0 to C_N_CASES - 1 loop
      v_per_entity(C_CASES(c).entity_id) := v_per_entity(C_CASES(c).entity_id) + 1;
    end loop;
    report "TEST PASSED: tb_wide_entities (" & integer'image(v_checked)
         & " vectors over " & integer'image(C_N_CASES) & " instances at widths up to "
         & integer'image(C_MAX_W) & " bits: "
         & integer'image(v_per_entity(E_ADD_SUB)) & " add_sub, "
         & integer'image(v_per_entity(E_FORMAT)) & " format, "
         & integer'image(v_per_entity(E_MULT)) & " mult and "
         & integer'image(v_per_entity(E_MULT_ADD)) & " mult_add, every edge and "
         & integer'image(C_SAMPLES) & " seeded samples in each)"
      severity note;
    wait;
  end process proc_main;

end architecture a_tb;
