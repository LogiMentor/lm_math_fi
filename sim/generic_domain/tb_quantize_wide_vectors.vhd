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
--       must be present, sample k carrying the value this bench draws for it
--       from its own seeded stream (SAMPLES below). The seed and the sampling
--       policy are this bench's; the file supplies neither, so it cannot
--       substitute easy values for the samples.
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
--   EDGE CATALOGUE. The catalogue of tb_wide_pkg, which both wide benches
--   share: from the source (old_w, old_bp) and the destination
--   (new_w, new_bp) alone, the six corners zero, one, all_ones, msb_only,
--   max_signed and msb_or_one; the ties in the dropped bits and their
--   neighbours in both signs; and one past each saturation bound, each where
--   it applies to the geometry. tb_wide_pkg lists every pattern.
--
--   SAMPLES. Plain xorshift64 (x ^= x << 13; x ^= x >> 7; x ^= x << 17, all
--   modulo 2**64), one stream for the whole file, seeded from C_SEED, a
--   constant of this bench, and never re-seeded. It runs C_WARMUP steps; each
--   further step then gives the next sample, through the geometries in
--   canonical order, the combinations of each in canonical order, and the
--   samples of each combination in order. Sample k of combination c (its
--   index in the canonical order of the domains) of geometry g (its index in
--   the canonical order of the geometries) is therefore stream output
--   (g x combinations + c) x C_SAMPLES + k, reduced to the source width. The
--   state is asserted never to be zero, which xorshift64 would never leave.
--   The canonical order of the geometries is strictly increasing
--   (old_w, old_bp, new_w, new_bp), and it is this bench's, not the file's:
--   the file must declare its geometries in that order, so it cannot choose
--   which block of the stream a geometry receives.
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
--     #! 1 <old_w> <old_bp> <new_w> <new_bp> <count> expected rows per geometry,
--                                                    in canonical order
--     #! 2 <seed>                                    the sample seed
--   A file must state the seed, for its readers, exactly once, and it must be
--   C_SEED; a missing statement fails naming C_SEED, and a second statement,
--   or another value, fails naming both values. A geometry declared out of
--   canonical order, or twice, fails naming it and its predecessor.
--
--   Every field is a whitespace-separated token. Integer fields are decimal;
--   value, expected and the seed are exactly 16 hex digits. A token with more
--   or fewer digits, two fields joined into one token, or text after the last
--   field fails, naming the line. tb_wide_pkg reads the fields.
--
-- The runner copies the vector file next to the work library before running.

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

library lm_math_fi_lib;
use lm_math_fi_lib.lm_math_fi_pkg.all;
use lm_math_fi_lib.tb_wide_pkg.all;

entity tb_quantize_wide_vectors is
  generic(
    g_vector_file : string := "f_lm_quantize_wide_vectors.txt"
    );
end entity tb_quantize_wide_vectors;

architecture a_tb of tb_quantize_wide_vectors is

  constant C_SAMPLES : integer := 32;
  constant C_WARMUP  : integer := 8;

  -- W2: the seed of the one sample stream. The file must restate it exactly
  -- once, and can never change it.
  constant C_SEED : t_word := x"9E3779B97F4A7C15";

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

  -- The domains, asked of the package through tb_wide_pkg, exactly as
  -- tb_quantize_vectors does.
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
      stream_start : t_word;        -- the stream just before this geometry's first sample
      stream_pos   : integer;       -- the sample stream_state was drawn for, -1 before any
      stream_state : t_word;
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

    -- The canonical order of the geometries: (old_w, old_bp, new_w, new_bp),
    -- compared field by field.
    function f_geometry_follows(g, prev : t_geometry) return boolean is
    begin
      if g.old_w /= prev.old_w then
        return g.old_w > prev.old_w;
      elsif g.old_bp /= prev.old_bp then
        return g.old_bp > prev.old_bp;
      elsif g.new_w /= prev.new_w then
        return g.new_w > prev.new_w;
      else
        return g.new_bp > prev.new_bp;
      end if;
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
    variable v_stated     : t_word;
    variable v_first_seed : t_word := (others => '0');
    variable v_seed_count : integer := 0;
    variable v_next_start : t_word := f_advance(C_SEED, C_WARMUP);
    variable v_pos        : integer;
    variable v_line_no    : integer := 0;
    variable v_covered    : t_class_set := (others => false);
    variable v_classes    : t_class_set;

    variable v_old_w, v_old_bp, v_old_arith : integer;
    variable v_new_w, v_new_bp, v_new_arith : integer;
    variable v_round, v_overflow            : integer;
    variable v_kind, v_index                : integer;
    variable v_value_slv    : std_logic_vector(C_MAX_W - 1 downto 0);
    variable v_expected_slv : std_logic_vector(C_MAX_W - 1 downto 0);
    variable v_value        : t_word;
    variable v_expected     : t_word;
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

    impure function f_where return string is
    begin
      return "tb_quantize_wide_vectors: line " & integer'image(v_line_no) & ": ";
    end function;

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
          assert v_geom_count < C_MAX_GEOM
            report "tb_quantize_wide_vectors: more geometries declared than this "
                 & "testbench supports (" & integer'image(C_MAX_GEOM) & ")"
            severity failure;
          v_g := v_geom_count;
          read_field(v_line, v_geoms(v_g).old_w, f_where,    "geometry old_width");
          read_field(v_line, v_geoms(v_g).old_bp, f_where,   "geometry old_binpnt");
          read_field(v_line, v_geoms(v_g).new_w, f_where,    "geometry new_width");
          read_field(v_line, v_geoms(v_g).new_bp, f_where,   "geometry new_binpnt");
          read_field(v_line, v_geoms(v_g).declared, f_where, "geometry count");
          expect_end(v_line, f_where, "the geometry count");
          assert v_geoms(v_g).old_w > 0 and v_geoms(v_g).old_w <= C_MAX_W
             and v_geoms(v_g).new_w > 0 and v_geoms(v_g).new_w <= C_MAX_W
            report "tb_quantize_wide_vectors: geometry " & f_geometry_image(v_geoms(v_g))
                 & " has a width outside 1 to " & integer'image(C_MAX_W)
            severity failure;
          -- W2: the declarations follow the canonical order, so that the order,
          -- and with it the block of the stream each geometry receives, is
          -- this bench's and not the file's.
          if v_g > 0 then
            assert f_geometry_follows(v_geoms(v_g), v_geoms(v_g - 1))
              report f_where & "the vector file declares the geometry "
                   & f_geometry_image(v_geoms(v_g)) & " after "
                   & f_geometry_image(v_geoms(v_g - 1))
                   & "; geometries are declared in strictly increasing canonical order of"
                   & " (old_w, old_bp, new_w, new_bp), and each receives the next block"
                   & " of the sample stream in that order"
              severity failure;
          end if;
          v_geoms(v_g).rows          := 0;
          v_geoms(v_g).have_prev     := false;
          v_geoms(v_g).disorder      := false;
          v_geoms(v_g).wrong_edges   := 0;
          v_geoms(v_g).wrong_samples := 0;
          v_geoms(v_g).edge_rows     := (others => 0);
          -- W2: the one stream reaches this geometry after every sample of
          -- the geometries before it in the canonical order.
          v_geoms(v_g).stream_start  := v_next_start;
          v_geoms(v_g).stream_state  := v_next_start;
          v_geoms(v_g).stream_pos    := -1;
          v_next_start := f_advance(v_next_start, C_COMBINATIONS * C_SAMPLES);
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
          report "tb_quantize_wide_vectors: unknown manifest directive "
               & integer'image(v_directive)
            severity failure;
        end if;
        next;
      end if;

      assert v_declared >= 0 and v_geom_count > 0
        report f_where & "the vector file carries vectors before its manifest, so its"
             & " coverage cannot be trusted"
        severity failure;

      read_field(v_line, v_old_w, f_where,     "old_width");
      read_field(v_line, v_old_bp, f_where,    "old_binpnt");
      read_field(v_line, v_old_arith, f_where, "old_arith");
      read_field(v_line, v_new_w, f_where,     "new_width");
      read_field(v_line, v_new_bp, f_where,    "new_binpnt");
      read_field(v_line, v_new_arith, f_where, "new_arith");
      read_field(v_line, v_round, f_where,     "rounding");
      read_field(v_line, v_overflow, f_where,  "overflow");
      read_field(v_line, v_kind, f_where,      "kind");
      read_field(v_line, v_index, f_where,     "index");
      read_hex(v_line, v_value, f_where,    "value");
      read_hex(v_line, v_expected, f_where, "expected");
      expect_end(v_line, f_where, "the expected value");
      v_value_slv    := std_logic_vector(v_value);
      v_expected_slv := std_logic_vector(v_expected);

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
        -- Forward along the stream from the last sample drawn for this
        -- geometry; from its start again only if the rows went backwards,
        -- which W4 reports.
        v_pos := v_combination * C_SAMPLES + v_index;
        if v_pos < v_geoms(v_g).stream_pos then
          v_geoms(v_g).stream_state := v_geoms(v_g).stream_start;
          v_geoms(v_g).stream_pos   := -1;
        end if;
        v_geoms(v_g).stream_state := f_advance(v_geoms(v_g).stream_state,
                                               v_pos - v_geoms(v_g).stream_pos);
        v_geoms(v_g).stream_pos   := v_pos;
        v_want := v_geoms(v_g).stream_state and f_mask(v_old_w);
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
    assert v_declared >= 0 and v_geom_count > 0
      report "tb_quantize_wide_vectors: the vector file lacks its total or its"
           & " geometries, so its coverage cannot be trusted"
      severity failure;
    assert v_seed_count = 1
      report "tb_quantize_wide_vectors: the vector file does not state the sample seed;"
           & " it must state this bench's seed 0x" & to_hstring(C_SEED)
           & " exactly once, as '#! 2 " & to_hstring(C_SEED) & "'"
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
