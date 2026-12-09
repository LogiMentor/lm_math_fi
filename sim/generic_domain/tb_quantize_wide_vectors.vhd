-- SPDX-License-Identifier: Apache-2.0
-- Copyright 2026 LogiMentor
--
-- Replays f_lm_quantize_wide_vectors.txt against the current lm_math_fi_pkg, at
-- source and destination widths up to 64 bits.
--
-- tb_quantize_vectors enumerates every input of narrow formats. A wide source
-- cannot be enumerated, so this bench requires two kinds of input instead, and
-- computes both itself: the file supplies expected values, not the inputs they
-- are expected for.
--
-- THE BENCH STATES THE REQUIREMENT. THE FILE ONLY SUPPLIES DATA.
--
--   W1  EDGES. For every geometry and every combination of source signedness,
--       destination signedness, rounding mode and overflow mode, every edge of
--       the catalogue below that applies to the geometry must be present, with
--       the bit pattern this bench computes for it from the geometry alone.
--   W2  SEEDED SAMPLES. For every geometry and combination, C_SAMPLES samples
--       must be present, sample k carrying the value this bench regenerates
--       from the seed the file declares. The file therefore cannot substitute
--       easy values for the samples.
--   W3  CLASSES. The declared geometries must between them cover every class
--       named below.
--   W4  ORDER AND COUNT. Within a geometry the rows must be strictly
--       increasing in the canonical order (old_arith, new_arith, rounding,
--       overflow, kind, index), and the geometry must carry exactly
--       (applicable edges + C_SAMPLES) x the product of the domain sizes rows.
--       As in tb_quantize_vectors, a strictly increasing sequence drawn from a
--       finite set, as long as the set, is that set in order.
--
--   The signedness, rounding and overflow domains are asked of lm_math_fi_pkg,
--   exactly as tb_quantize_vectors does, so a mode added to the package is
--   required here in every combination on the next run.
--
--   EDGE CATALOGUE. With the source (old_w, old_bp), the destination
--   (new_w, new_bp), and d = old_bp - new_bp the number of fraction bits
--   dropped, every pattern is old_w bits, taken modulo 2**old_w:
--     always           zero, one, all_ones, msb_only, max_signed, msb_or_one
--     1 <= d <= old_w-3, with half = 2**(d-1) in the dropped bits:
--                      tie_keep_even_pos  ( 2 << d) + half
--                      tie_keep_odd_pos   ( 1 << d) + half
--                      below_tie_pos      ( 2 << d) + half - 1
--                      tie_keep_even_neg  (-2 << d) + half
--                      tie_keep_odd_neg   (-1 << d) + half
--                      below_tie_neg      (-2 << d) + half - 1
--     2 <= d <= old_w-3:
--                      above_tie_pos      ( 2 << d) + half + 1
--                      above_tie_neg      (-2 << d) + half + 1
--     d >= 0, one past each saturation bound, in source units:
--                      past_signed_max    2**(new_w-1+d)        if new_w-1+d <= old_w-1
--                      past_signed_min    -(2**(new_w-1+d)+2**d) if new_w-1+d <= old_w-2
--                      past_unsigned_max  2**(new_w+d)          if new_w+d <= old_w-1
--                      past_unsigned_min  -(2**d)               if d <= old_w-1
--
--   SAMPLES. Plain xorshift64 (x ^= x << 13; x ^= x >> 7; x ^= x << 17, all
--   modulo 2**64). The stream of geometry g (its index in declaration order)
--   and combination c (its index in the canonical order of the domains) starts
--   at seed XOR ((g + 1) << 32) XOR (c + 1), runs C_WARMUP steps, and sample k
--   is the state after k + 1 further steps, reduced to the source width.
--
--   CLASSES. A source wider than 53 bits; a destination wider than 32 bits; a
--   fractional reduction of a source wider than 53 bits, whose raw value can
--   exceed 2**53; a 64-bit source or destination; more than 32 fraction bits
--   dropped, so that a scan of the dropped bits limited to 32 is caught.
--
--   scripts/gen_format_vectors.py mirrors the catalogue and the stream, and
--   emits in the canonical order. A generator that does not must be changed
--   to, because the requirement is the bench's, not the file's.
--
--   The manifest is enforced on top, because it catches a file inconsistent
--   with itself:
--     #! 0 <total>                                   expected number of rows
--     #! 1 <old_w> <old_bp> <new_w> <new_bp> <count> expected rows per geometry
--     #! 2 <seed>                                    sample seed, 16 hex digits
--
-- The runner copies the vector file next to the work library before running.

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

library lm_math_fi_lib;
use lm_math_fi_lib.lm_math_fi_pkg.all;

entity tb_quantize_wide_vectors is
  generic(
    g_vector_file : string := "f_lm_quantize_wide_vectors.txt"
    );
end entity tb_quantize_wide_vectors;

architecture a_tb of tb_quantize_wide_vectors is

  constant C_MAX_W   : integer := 64;
  constant C_SAMPLES : integer := 32;
  constant C_WARMUP  : integer := 8;
  constant C_EDGES   : integer := 18;

  subtype t_word is unsigned(C_MAX_W - 1 downto 0);
  type t_edge_values is array (0 to C_EDGES - 1) of t_word;
  type t_edge_flags is array (0 to C_EDGES - 1) of boolean;

  function f_edge_name(id : integer) return string is
  begin
    case id is
      when 0  => return "zero";
      when 1  => return "one";
      when 2  => return "all_ones";
      when 3  => return "msb_only";
      when 4  => return "max_signed";
      when 5  => return "msb_or_one";
      when 6  => return "tie_keep_even_pos";
      when 7  => return "tie_keep_odd_pos";
      when 8  => return "below_tie_pos";
      when 9  => return "above_tie_pos";
      when 10 => return "tie_keep_even_neg";
      when 11 => return "tie_keep_odd_neg";
      when 12 => return "below_tie_neg";
      when 13 => return "above_tie_neg";
      when 14 => return "past_signed_max";
      when 15 => return "past_signed_min";
      when 16 => return "past_unsigned_max";
      when 17 => return "past_unsigned_min";
      when others => return "unknown edge " & integer'image(id);
    end case;
  end function;

  function f_pow2(e : integer) return t_word is
  begin
    return shift_left(to_unsigned(1, C_MAX_W), e);
  end function;

  function f_mask(width : integer) return t_word is
    variable v : t_word := (others => '0');
  begin
    v(width - 1 downto 0) := (others => '1');
    return v;
  end function;

  -- W1: which catalogue edges apply to a geometry ...
  function f_edge_applies(ow, obp, nw, nbp : integer) return t_edge_flags is
    constant d : integer := obp - nbp;
    variable v : t_edge_flags := (others => false);
  begin
    for id in 0 to 5 loop
      v(id) := true;
    end loop;
    if d >= 1 and d <= ow - 3 then
      v(6) := true; v(7) := true; v(8) := true;
      v(10) := true; v(11) := true; v(12) := true;
      if d >= 2 then
        v(9) := true; v(13) := true;
      end if;
    end if;
    if d >= 0 then
      v(14) := nw - 1 + d <= ow - 1;
      v(15) := nw - 1 + d <= ow - 2;
      v(16) := nw + d <= ow - 1;
      v(17) := d <= ow - 1;
    end if;
    return v;
  end function;

  -- ... and the pattern of each, from the geometry alone.
  function f_edge_values(ow, obp, nw, nbp : integer) return t_edge_values is
    constant d     : integer := obp - nbp;
    constant C_APP : t_edge_flags := f_edge_applies(ow, obp, nw, nbp);
    constant C_0   : t_word := (others => '0');
    variable v     : t_edge_values := (others => (others => '0'));
    variable half  : t_word;
  begin
    v(0) := C_0;
    v(1) := f_pow2(0);
    v(2) := f_mask(ow);
    v(3) := f_pow2(ow - 1);
    v(4) := f_pow2(ow - 1) - 1;
    v(5) := f_pow2(ow - 1) or f_pow2(0);
    if C_APP(6) then
      half := f_pow2(d - 1);
      v(6)  := f_pow2(d + 1) + half;
      v(7)  := f_pow2(d) + half;
      v(8)  := f_pow2(d + 1) + half - 1;
      v(10) := (C_0 - f_pow2(d + 1)) + half;
      v(11) := (C_0 - f_pow2(d)) + half;
      v(12) := (C_0 - f_pow2(d + 1)) + half - 1;
      if C_APP(9) then
        v(9)  := f_pow2(d + 1) + half + 1;
        v(13) := (C_0 - f_pow2(d + 1)) + half + 1;
      end if;
    end if;
    if C_APP(14) then
      v(14) := f_pow2(nw - 1 + d);
    end if;
    if C_APP(15) then
      v(15) := C_0 - (f_pow2(nw - 1 + d) + f_pow2(d));
    end if;
    if C_APP(16) then
      v(16) := f_pow2(nw + d);
    end if;
    if C_APP(17) then
      v(17) := C_0 - f_pow2(d);
    end if;
    for id in 0 to C_EDGES - 1 loop
      v(id) := v(id) and f_mask(ow);
    end loop;
    return v;
  end function;

  function f_edge_count(app : t_edge_flags) return integer is
    variable v : integer := 0;
  begin
    for id in 0 to C_EDGES - 1 loop
      if app(id) then
        v := v + 1;
      end if;
    end loop;
    return v;
  end function;

  -- W2: plain xorshift64.
  function f_xorshift64(s : t_word) return t_word is
    variable v : t_word := s;
  begin
    v := v xor shift_left(v, 13);
    v := v xor shift_right(v, 7);
    v := v xor shift_left(v, 17);
    return v;
  end function;

  function f_stream_start(seed : t_word; geometry, combination : integer) return t_word is
  begin
    return seed xor shift_left(to_unsigned(geometry + 1, C_MAX_W), 32)
                xor to_unsigned(combination + 1, C_MAX_W);
  end function;

  function f_sample(seed : t_word; geometry, combination, k, width : integer) return t_word is
    variable v : t_word := f_stream_start(seed, geometry, combination);
  begin
    for i in 1 to C_WARMUP + k + 1 loop
      v := f_xorshift64(v);
    end loop;
    return v and f_mask(width);
  end function;

  -- W3: the classes the declared geometries must cover.
  type t_class is (SRC_ABOVE_53, DST_ABOVE_32, REDUCTION_ABOVE_2_53, SIDE_OF_64, DROPPED_ABOVE_32);
  type t_class_set is array (t_class) of boolean;

  function f_classes(ow, obp, nw, nbp : integer) return t_class_set is
    variable v : t_class_set := (others => false);
  begin
    v(SRC_ABOVE_53)         := ow > 53;
    v(DST_ABOVE_32)         := nw > 32;
    v(REDUCTION_ABOVE_2_53) := obp > nbp and ow >= 54;
    v(SIDE_OF_64)           := ow >= 64 or nw >= 64;
    v(DROPPED_ABOVE_32)     := obp - nbp > 32;
    return v;
  end function;

  function f_class_name(c : t_class) return string is
  begin
    case c is
      when SRC_ABOVE_53         => return "source wider than 53 bits";
      when DST_ABOVE_32         => return "destination wider than 32 bits";
      when REDUCTION_ABOVE_2_53 => return "fractional reduction of a raw value above 2**53";
      when SIDE_OF_64           => return "a 64-bit side";
      when DROPPED_ABOVE_32     => return "more than 32 fraction bits dropped";
    end case;
  end function;

  -- The domains, asked of the package exactly as tb_quantize_vectors does.
  constant C_MODE_LO : integer := -32;
  constant C_MODE_HI : integer := 255;
  type t_mode_set is array (C_MODE_LO to C_MODE_HI) of boolean;
  type t_mode_pos is array (C_MODE_LO to C_MODE_HI) of integer;

  function f_valid_arith_modes return t_mode_set is
    variable v : t_mode_set := (others => false);
  begin
    for m in C_MODE_LO to C_MODE_HI loop
      v(m) := f_lm_valid_representation(m);
    end loop;
    return v;
  end function;

  function f_valid_round_modes return t_mode_set is
    variable v : t_mode_set := (others => false);
  begin
    for m in C_MODE_LO to C_MODE_HI loop
      v(m) := f_lm_valid_round_mode(m);
    end loop;
    return v;
  end function;

  function f_valid_overflow_modes return t_mode_set is
    variable v : t_mode_set := (others => false);
  begin
    for m in C_MODE_LO to C_MODE_HI loop
      v(m) := f_lm_valid_overflow(m);
    end loop;
    return v;
  end function;

  function f_mode_count(s : t_mode_set) return integer is
    variable v : integer := 0;
  begin
    for m in C_MODE_LO to C_MODE_HI loop
      if s(m) then
        v := v + 1;
      end if;
    end loop;
    return v;
  end function;

  -- Each valid value's position among the valid values, ascending.
  function f_positions(s : t_mode_set) return t_mode_pos is
    variable v : t_mode_pos := (others => -1);
    variable n : integer := 0;
  begin
    for m in C_MODE_LO to C_MODE_HI loop
      if s(m) then
        v(m) := n;
        n := n + 1;
      end if;
    end loop;
    return v;
  end function;

  constant C_REQUIRED_ARITHS : t_mode_set := f_valid_arith_modes;
  constant C_REQUIRED_ROUNDS : t_mode_set := f_valid_round_modes;
  constant C_REQUIRED_OVFS   : t_mode_set := f_valid_overflow_modes;
  constant C_ARITH_POS       : t_mode_pos := f_positions(C_REQUIRED_ARITHS);
  constant C_ROUND_POS       : t_mode_pos := f_positions(C_REQUIRED_ROUNDS);
  constant C_OVF_POS         : t_mode_pos := f_positions(C_REQUIRED_OVFS);
  constant C_N_ARITHS        : integer := f_mode_count(C_REQUIRED_ARITHS);
  constant C_N_ROUNDS        : integer := f_mode_count(C_REQUIRED_ROUNDS);
  constant C_N_OVFS          : integer := f_mode_count(C_REQUIRED_OVFS);
  constant C_COMBINATIONS    : integer := C_N_ARITHS * C_N_ARITHS * C_N_ROUNDS * C_N_OVFS;

begin

  proc_main : process
    constant C_MAX_GEOM : integer := 16;

    -- One row of one geometry, in the fields the canonical order compares.
    type t_tuple is record
      old_arith : integer;
      new_arith : integer;
      rounding  : integer;
      overflow  : integer;
      kind      : integer;
      index     : integer;
    end record;
    type t_edge_counts is array (0 to C_EDGES - 1) of integer;
    type t_geometry is record
      old_w       : integer;
      old_bp      : integer;
      new_w       : integer;
      new_bp      : integer;
      declared    : integer;
      rows        : integer;
      applies     : t_edge_flags;
      values      : t_edge_values;
      edges       : integer;
      edge_rows   : t_edge_counts;  -- per edge, the combinations it appeared in
      have_prev   : boolean;
      prev        : t_tuple;
      disorder    : boolean;
      bad         : t_tuple;
      bad_prev    : t_tuple;
      wrong_edges : integer;        -- edge rows whose input is not the edge
      wrong_samples : integer;      -- sample rows whose input is not the sample
    end record;
    type t_geometry_array is array (0 to C_MAX_GEOM - 1) of t_geometry;

    function f_tuple_image(t : t_tuple) return string is
    begin
      return "(old_arith=" & integer'image(t.old_arith)
           & ", new_arith=" & integer'image(t.new_arith)
           & ", rounding=" & integer'image(t.rounding)
           & ", overflow=" & integer'image(t.overflow)
           & ", kind=" & integer'image(t.kind)
           & ", index=" & integer'image(t.index) & ")";
    end function;

    function f_follows(cur, prev : t_tuple) return boolean is
    begin
      if cur.old_arith /= prev.old_arith then
        return cur.old_arith > prev.old_arith;
      end if;
      if cur.new_arith /= prev.new_arith then
        return cur.new_arith > prev.new_arith;
      end if;
      if cur.rounding /= prev.rounding then
        return cur.rounding > prev.rounding;
      end if;
      if cur.overflow /= prev.overflow then
        return cur.overflow > prev.overflow;
      end if;
      if cur.kind /= prev.kind then
        return cur.kind > prev.kind;
      end if;
      return cur.index > prev.index;
    end function;

    function f_geometry_image(g : t_geometry) return string is
    begin
      return "(" & integer'image(g.old_w) & "," & integer'image(g.old_bp) & ")->("
           & integer'image(g.new_w) & "," & integer'image(g.new_bp) & ")";
    end function;

    function f_combination_image(t : t_tuple) return string is
    begin
      return "old_arith=" & integer'image(t.old_arith)
           & " new_arith=" & integer'image(t.new_arith)
           & " rounding=" & integer'image(t.rounding)
           & " overflow=" & integer'image(t.overflow);
    end function;

    function f_input_image(t : t_tuple) return string is
    begin
      if t.kind = 0 then
        return "edge '" & f_edge_name(t.index) & "'";
      end if;
      return "sample " & integer'image(t.index);
    end function;

    file     f_vec      : text;
    variable v_stat     : file_open_status;
    variable v_line     : line;
    variable v_char     : character;
    variable v_good     : boolean;

    variable v_geoms      : t_geometry_array;
    variable v_geom_count : integer := 0;
    variable v_declared   : integer := -1;
    variable v_directive  : integer;
    variable v_seed_slv   : std_logic_vector(C_MAX_W - 1 downto 0);
    variable v_seed       : t_word := (others => '0');
    variable v_have_seed  : boolean := false;
    variable v_covered    : t_class_set := (others => false);
    variable v_classes    : t_class_set;

    variable v_old_w, v_old_bp, v_old_arith : integer;
    variable v_new_w, v_new_bp, v_new_arith : integer;
    variable v_round, v_overflow            : integer;
    variable v_kind, v_index                : integer;
    variable v_value_slv    : std_logic_vector(C_MAX_W - 1 downto 0);
    variable v_expected_slv : std_logic_vector(C_MAX_W - 1 downto 0);
    variable v_value        : t_word;
    variable v_want         : t_word;
    variable v_tuple        : t_tuple;
    variable v_combination  : integer;
    variable v_g            : integer;

    variable v_in  : std_logic_vector(C_MAX_W - 1 downto 0);
    variable v_exp : std_logic_vector(C_MAX_W - 1 downto 0);
    variable v_act : std_logic_vector(C_MAX_W - 1 downto 0);

    variable v_checked  : integer := 0;
    variable v_short    : integer := 0;
    variable v_failed   : integer;
    variable v_product  : integer;

    procedure read_field(variable l : inout line; variable v : out integer;
                         constant what : string) is
      variable v_got : boolean;
    begin
      read(l, v, v_got);
      assert v_got
        report "tb_quantize_wide_vectors: malformed line, could not read " & what
        severity failure;
    end procedure;

    procedure read_hex(variable l : inout line; variable v : out std_logic_vector;
                       constant what : string) is
      variable v_got : boolean;
    begin
      hread(l, v, v_got);
      assert v_got
        report "tb_quantize_wide_vectors: malformed line, could not read " & what
             & " as 16 hex digits"
        severity failure;
    end procedure;
  begin
    assert not C_REQUIRED_ARITHS(C_MODE_LO) and not C_REQUIRED_ARITHS(C_MODE_HI)
       and not C_REQUIRED_ROUNDS(C_MODE_LO) and not C_REQUIRED_ROUNDS(C_MODE_HI)
       and not C_REQUIRED_OVFS(C_MODE_LO) and not C_REQUIRED_OVFS(C_MODE_HI)
      report "tb_quantize_wide_vectors: a signedness or mode the package accepts sits"
           & " at the edge of the window this testbench sweeps (" & integer'image(C_MODE_LO)
           & " to " & integer'image(C_MODE_HI) & "); widen C_MODE_LO/C_MODE_HI"
      severity failure;
    assert C_COMBINATIONS > 0
      report "tb_quantize_wide_vectors: the package accepts no signedness, no rounding"
           & " mode or no overflow mode in the swept window, so the requirements would"
           & " be vacuous"
      severity failure;

    file_open(v_stat, f_vec, g_vector_file, read_mode);
    assert v_stat = open_ok
      report "tb_quantize_wide_vectors: cannot open vector file '" & g_vector_file & "'"
      severity failure;

    while not endfile(f_vec) loop
      readline(f_vec, v_line);
      if v_line'length = 0 then
        next;
      end if;

      if v_line(v_line'left) = '#' then
        if v_line'length < 2 or v_line(v_line'left + 1) /= '!' then
          next;
        end if;
        read(v_line, v_char);
        read(v_line, v_char);
        read_field(v_line, v_directive, "manifest directive");
        if v_directive = 0 then
          read_field(v_line, v_declared, "manifest total");
        elsif v_directive = 1 then
          assert v_geom_count < C_MAX_GEOM
            report "tb_quantize_wide_vectors: more geometries declared than this "
                 & "testbench supports (" & integer'image(C_MAX_GEOM) & ")"
            severity failure;
          v_g := v_geom_count;
          read_field(v_line, v_geoms(v_g).old_w,    "geometry old_width");
          read_field(v_line, v_geoms(v_g).old_bp,   "geometry old_binpnt");
          read_field(v_line, v_geoms(v_g).new_w,    "geometry new_width");
          read_field(v_line, v_geoms(v_g).new_bp,   "geometry new_binpnt");
          read_field(v_line, v_geoms(v_g).declared, "geometry count");
          assert v_geoms(v_g).old_w > 0 and v_geoms(v_g).old_w <= C_MAX_W
             and v_geoms(v_g).new_w > 0 and v_geoms(v_g).new_w <= C_MAX_W
            report "tb_quantize_wide_vectors: geometry " & f_geometry_image(v_geoms(v_g))
                 & " has a width outside 1 to " & integer'image(C_MAX_W)
            severity failure;
          v_geoms(v_g).rows          := 0;
          v_geoms(v_g).have_prev     := false;
          v_geoms(v_g).disorder      := false;
          v_geoms(v_g).wrong_edges   := 0;
          v_geoms(v_g).wrong_samples := 0;
          v_geoms(v_g).edge_rows     := (others => 0);
          v_geoms(v_g).applies := f_edge_applies(v_geoms(v_g).old_w, v_geoms(v_g).old_bp,
                                                 v_geoms(v_g).new_w, v_geoms(v_g).new_bp);
          v_geoms(v_g).values  := f_edge_values(v_geoms(v_g).old_w, v_geoms(v_g).old_bp,
                                                v_geoms(v_g).new_w, v_geoms(v_g).new_bp);
          v_geoms(v_g).edges   := f_edge_count(v_geoms(v_g).applies);
          -- W3 accumulates here, from the geometry itself.
          v_classes := f_classes(v_geoms(v_g).old_w, v_geoms(v_g).old_bp,
                                 v_geoms(v_g).new_w, v_geoms(v_g).new_bp);
          for c in t_class loop
            v_covered(c) := v_covered(c) or v_classes(c);
          end loop;
          v_geom_count := v_geom_count + 1;
        elsif v_directive = 2 then
          read_hex(v_line, v_seed_slv, "the sample seed");
          v_seed := unsigned(v_seed_slv);
          v_have_seed := true;
          assert v_seed /= 0
            report "tb_quantize_wide_vectors: the declared sample seed is zero, which"
                 & " xorshift64 never leaves, so every sample would be zero"
            severity failure;
        else
          report "tb_quantize_wide_vectors: unknown manifest directive "
               & integer'image(v_directive)
            severity failure;
        end if;
        next;
      end if;

      assert v_declared >= 0 and v_geom_count > 0 and v_have_seed
        report "tb_quantize_wide_vectors: the vector file carries vectors before its"
             & " manifest and seed are complete, so its coverage cannot be trusted"
        severity failure;

      read_field(v_line, v_old_w,     "old_width");
      read_field(v_line, v_old_bp,    "old_binpnt");
      read_field(v_line, v_old_arith, "old_arith");
      read_field(v_line, v_new_w,     "new_width");
      read_field(v_line, v_new_bp,    "new_binpnt");
      read_field(v_line, v_new_arith, "new_arith");
      read_field(v_line, v_round,     "rounding");
      read_field(v_line, v_overflow,  "overflow");
      read_field(v_line, v_kind,      "kind");
      read_field(v_line, v_index,     "index");
      read_hex(v_line, v_value_slv,    "value");
      read_hex(v_line, v_expected_slv, "expected");

      v_g := -1;
      for g in 0 to v_geom_count - 1 loop
        if v_geoms(g).old_w = v_old_w and v_geoms(g).old_bp = v_old_bp
           and v_geoms(g).new_w = v_new_w and v_geoms(g).new_bp = v_new_bp then
          v_g := g;
        end if;
      end loop;
      assert v_g >= 0
        report "tb_quantize_wide_vectors: a vector has geometry ("
             & integer'image(v_old_w) & "," & integer'image(v_old_bp) & ")->("
             & integer'image(v_new_w) & "," & integer'image(v_new_bp) & ")"
             & " which the manifest does not declare"
        severity failure;

      assert v_old_arith >= C_MODE_LO and v_old_arith <= C_MODE_HI
         and v_new_arith >= C_MODE_LO and v_new_arith <= C_MODE_HI
         and v_round >= C_MODE_LO and v_round <= C_MODE_HI
         and v_overflow >= C_MODE_LO and v_overflow <= C_MODE_HI
         and C_REQUIRED_ARITHS(v_old_arith) and C_REQUIRED_ARITHS(v_new_arith)
         and C_REQUIRED_ROUNDS(v_round) and C_REQUIRED_OVFS(v_overflow)
        report "tb_quantize_wide_vectors: a vector for geometry "
             & f_geometry_image(v_geoms(v_g)) & " carries a signedness or mode the"
             & " package does not accept: old_arith=" & integer'image(v_old_arith)
             & " new_arith=" & integer'image(v_new_arith)
             & " rounding=" & integer'image(v_round)
             & " overflow=" & integer'image(v_overflow)
        severity failure;
      assert (v_kind = 0 and v_index >= 0 and v_index < C_EDGES)
          or (v_kind = 1 and v_index >= 0 and v_index < C_SAMPLES)
        report "tb_quantize_wide_vectors: a vector for geometry "
             & f_geometry_image(v_geoms(v_g)) & " has kind " & integer'image(v_kind)
             & " and index " & integer'image(v_index) & ", which is neither an edge id"
             & " (kind 0, 0 to " & integer'image(C_EDGES - 1) & ") nor a sample number"
             & " (kind 1, 0 to " & integer'image(C_SAMPLES - 1) & ")"
        severity failure;
      assert v_kind /= 0 or v_geoms(v_g).applies(v_index)
        report "tb_quantize_wide_vectors: geometry " & f_geometry_image(v_geoms(v_g))
             & " carries edge '" & f_edge_name(v_index) & "', which does not apply to it"
        severity failure;

      v_value := unsigned(v_value_slv);
      assert (v_value and not f_mask(v_old_w)) = 0
         and (unsigned(v_expected_slv) and not f_mask(v_new_w)) = 0
        report "tb_quantize_wide_vectors: a vector for geometry "
             & f_geometry_image(v_geoms(v_g)) & " sets bits above its source or"
             & " destination width"
        severity failure;

      v_tuple := (old_arith => v_old_arith, new_arith => v_new_arith, rounding => v_round,
                  overflow => v_overflow, kind => v_kind, index => v_index);
      v_combination := ((C_ARITH_POS(v_old_arith) * C_N_ARITHS + C_ARITH_POS(v_new_arith))
                        * C_N_ROUNDS + C_ROUND_POS(v_round)) * C_N_OVFS + C_OVF_POS(v_overflow);

      -- W1 and W2: the input must be the one this bench computes for the row.
      if v_kind = 0 then
        v_want := v_geoms(v_g).values(v_index);
        v_geoms(v_g).edge_rows(v_index) := v_geoms(v_g).edge_rows(v_index) + 1;
        if v_value /= v_want then
          v_geoms(v_g).wrong_edges := v_geoms(v_g).wrong_edges + 1;
          if v_geoms(v_g).wrong_edges = 1 then
            report "tb_quantize_wide_vectors: geometry " & f_geometry_image(v_geoms(v_g))
                 & " " & f_combination_image(v_tuple) & " edge '" & f_edge_name(v_index)
                 & "': file input 0x" & to_hstring(v_value) & ", the edge is 0x"
                 & to_hstring(v_want)
              severity note;
          end if;
        end if;
      else
        v_want := f_sample(v_seed, v_g, v_combination, v_index, v_old_w);
        if v_value /= v_want then
          v_geoms(v_g).wrong_samples := v_geoms(v_g).wrong_samples + 1;
          if v_geoms(v_g).wrong_samples = 1 then
            report "tb_quantize_wide_vectors: geometry " & f_geometry_image(v_geoms(v_g))
                 & " " & f_combination_image(v_tuple) & " sample "
                 & integer'image(v_index) & ": file input 0x" & to_hstring(v_value)
                 & ", seeded sequence 0x" & to_hstring(v_want)
              severity note;
          end if;
        end if;
      end if;

      -- W4: canonical order, first violation per geometry kept.
      if v_geoms(v_g).have_prev and not v_geoms(v_g).disorder then
        if not f_follows(v_tuple, v_geoms(v_g).prev) then
          v_geoms(v_g).disorder := true;
          v_geoms(v_g).bad      := v_tuple;
          v_geoms(v_g).bad_prev := v_geoms(v_g).prev;
        end if;
      end if;
      v_geoms(v_g).have_prev := true;
      v_geoms(v_g).prev      := v_tuple;
      v_geoms(v_g).rows      := v_geoms(v_g).rows + 1;

      v_in  := v_value_slv;
      v_exp := v_expected_slv;
      v_act := (others => '0');
      v_act(v_new_w - 1 downto 0) := f_lm_quantize(v_in(v_old_w - 1 downto 0),
                                                   v_new_w, v_new_bp, v_new_arith,
                                                   v_old_w, v_old_bp, v_old_arith,
                                                   v_round, v_overflow);
      v_checked := v_checked + 1;
      assert v_act = v_exp
        report "tb_quantize_wide_vectors: MISMATCH " & f_geometry_image(v_geoms(v_g))
             & " " & f_combination_image(v_tuple) & " " & f_input_image(v_tuple)
             & " value=0x" & to_hstring(v_value_slv)
             & " expected=0x" & to_hstring(v_exp(v_new_w - 1 downto 0))
             & " actual=0x" & to_hstring(v_act(v_new_w - 1 downto 0))
        severity error;
    end loop;

    file_close(f_vec);

    -- Manifest consistency ---------------------------------------------------
    assert v_declared >= 0 and v_geom_count > 0 and v_have_seed
      report "tb_quantize_wide_vectors: the vector file lacks its total, its geometries"
           & " or its seed, so its coverage cannot be trusted"
      severity failure;
    assert v_checked = v_declared
      report "tb_quantize_wide_vectors: consumed " & integer'image(v_checked)
           & " vectors but the manifest declares " & integer'image(v_declared)
           & "; the vector file has been truncated or padded"
      severity failure;
    for g in 0 to v_geom_count - 1 loop
      if v_geoms(g).rows /= v_geoms(g).declared then
        v_short := v_short + 1;
        report "tb_quantize_wide_vectors: geometry " & f_geometry_image(v_geoms(g))
             & " declares " & integer'image(v_geoms(g).declared) & " rows but "
             & integer'image(v_geoms(g).rows) & " were present"
          severity note;
      end if;
    end loop;
    assert v_short = 0
      report "tb_quantize_wide_vectors: " & integer'image(v_short)
           & " geometries do not carry the number of rows the manifest declares"
      severity failure;

    -- W1: every applicable edge, in every combination, with its pattern ------
    v_failed := 0;
    for g in 0 to v_geom_count - 1 loop
      for id in 0 to C_EDGES - 1 loop
        if v_geoms(g).applies(id) and v_geoms(g).edge_rows(id) /= C_COMBINATIONS then
          v_failed := v_failed + 1;
          report "tb_quantize_wide_vectors: geometry " & f_geometry_image(v_geoms(g))
               & ": edge '" & f_edge_name(id) & "' absent in "
               & integer'image(C_COMBINATIONS - v_geoms(g).edge_rows(id)) & " of "
               & integer'image(C_COMBINATIONS) & " combinations"
            severity note;
        end if;
      end loop;
      if v_geoms(g).wrong_edges > 0 then
        v_failed := v_failed + 1;
        report "tb_quantize_wide_vectors: geometry " & f_geometry_image(v_geoms(g))
             & ": " & integer'image(v_geoms(g).wrong_edges)
             & " edge rows do not carry the edge's pattern; the first is noted above"
          severity note;
      end if;
    end loop;
    assert v_failed = 0
      report "tb_quantize_wide_vectors: W1 fails: " & integer'image(v_failed)
           & " edge shortfalls; every edge that applies to a geometry must appear,"
           & " with its pattern, in every combination"
      severity failure;

    -- W2: every sample from the seeded sequence ------------------------------
    v_failed := 0;
    for g in 0 to v_geom_count - 1 loop
      if v_geoms(g).wrong_samples > 0 then
        v_failed := v_failed + 1;
        report "tb_quantize_wide_vectors: geometry " & f_geometry_image(v_geoms(g))
             & ": " & integer'image(v_geoms(g).wrong_samples)
             & " sample rows do not follow the seeded sequence; the first is noted above"
          severity note;
      end if;
    end loop;
    assert v_failed = 0
      report "tb_quantize_wide_vectors: W2 fails: " & integer'image(v_failed)
           & " geometries carry samples that are not the seeded sequence"
      severity failure;

    -- W3: the classes -------------------------------------------------------
    v_failed := 0;
    for c in t_class loop
      if not v_covered(c) then
        v_failed := v_failed + 1;
        report "tb_quantize_wide_vectors: no declared geometry covers the class '"
             & f_class_name(c) & "'"
          severity note;
      end if;
    end loop;
    assert v_failed = 0
      report "tb_quantize_wide_vectors: W3 fails: " & integer'image(v_failed)
           & " of the classes this testbench requires are not covered"
      severity failure;

    -- W4: canonical order, then the count -----------------------------------
    v_failed := 0;
    for g in 0 to v_geom_count - 1 loop
      if v_geoms(g).disorder then
        v_failed := v_failed + 1;
        report "tb_quantize_wide_vectors: geometry " & f_geometry_image(v_geoms(g))
             & " row " & f_tuple_image(v_geoms(g).bad)
             & " does not follow its predecessor " & f_tuple_image(v_geoms(g).bad_prev)
             & " in the canonical order"
          severity note;
      end if;
    end loop;
    assert v_failed = 0
      report "tb_quantize_wide_vectors: W4 fails: " & integer'image(v_failed)
           & " geometries carry a row out of the canonical order (old_arith, new_arith,"
           & " rounding, overflow, kind, index)"
      severity failure;
    v_failed := 0;
    for g in 0 to v_geom_count - 1 loop
      v_product := (v_geoms(g).edges + C_SAMPLES) * C_COMBINATIONS;
      if v_geoms(g).rows /= v_product then
        v_failed := v_failed + 1;
        report "tb_quantize_wide_vectors: geometry " & f_geometry_image(v_geoms(g))
             & " carries " & integer'image(v_geoms(g).rows) & " rows, but ("
             & integer'image(v_geoms(g).edges) & " edges + "
             & integer'image(C_SAMPLES) & " samples) x "
             & integer'image(C_COMBINATIONS) & " combinations is "
             & integer'image(v_product)
          severity note;
      end if;
    end loop;
    assert v_failed = 0
      report "tb_quantize_wide_vectors: W4 fails: " & integer'image(v_failed)
           & " geometries do not carry exactly the rows their edges, samples and"
           & " combinations imply"
      severity failure;

    report "TEST PASSED: tb_quantize_wide_vectors (" & integer'image(v_checked)
         & " f_lm_quantize vectors over " & integer'image(v_geom_count)
         & " geometries up to " & integer'image(C_MAX_W) & " bits, every applicable edge"
         & " and " & integer'image(C_SAMPLES) & " seeded samples in each of "
         & integer'image(C_COMBINATIONS) & " combinations, all "
         & integer'image(t_class'pos(t_class'high) + 1) & " required classes covered)"
      severity note;
    wait;
  end process proc_main;

end architecture a_tb;
