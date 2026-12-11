-- SPDX-License-Identifier: Apache-2.0
-- Copyright 2026 LogiMentor
--
-- What the two wide benches share: tb_quantize_wide_vectors, which replays
-- f_lm_quantize, and tb_wide_entities, which replays the entities. Each bench
-- states its own requirements; this package holds the pieces of them that are
-- the same in both, so that there is one copy of each:
--
--   EDGE CATALOGUE  the named source patterns of a geometry. With the source
--                   (old_w, old_bp), the destination (new_w, new_bp), and
--                   d = old_bp - new_bp the number of fraction bits dropped,
--                   every pattern is old_w bits, taken modulo 2**old_w:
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
--                   The six that always apply are also the corners of an
--                   operand of any width (f_corner).
--
--   STREAM          plain xorshift64 (x ^= x << 13; x ^= x >> 7; x ^= x << 17,
--                   all modulo 2**64). The state is asserted never to be zero,
--                   which xorshift64 would never leave. Each bench declares its
--                   own seed and its own sampling policy.
--
--   DOMAINS         the signednesses, rounding modes and overflow modes the
--                   package accepts, asked of lm_math_fi_pkg exactly as
--                   tb_quantize_vectors does, so that a mode added to the
--                   package is required on the next run.
--
--   FIELDS          every field of a vector file is a whitespace-separated
--                   token, checked whole: integer fields are decimal, hex
--                   fields exactly C_HEX_DIGITS digits. A token with more or
--                   fewer digits, two fields joined into one token, or text
--                   after the last field fails, naming the line the caller
--                   passes in.

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use std.textio.all;

library lm_math_fi_lib;
use lm_math_fi_lib.lm_math_fi_pkg.all;

package tb_wide_pkg is

  constant C_MAX_W : integer := 64;
  subtype t_word is unsigned(C_MAX_W - 1 downto 0);

  -- The edge catalogue ------------------------------------------------------
  constant C_EDGES  : integer := 18;
  constant C_CORNERS : integer := 6;
  type t_edge_values is array (0 to C_EDGES - 1) of t_word;
  type t_edge_flags is array (0 to C_EDGES - 1) of boolean;

  function f_edge_name(id : integer) return string;
  function f_pow2(e : integer) return t_word;
  function f_mask(width : integer) return t_word;
  function f_corner(width, id : integer) return t_word;
  function f_edge_applies(ow, obp, nw, nbp : integer) return t_edge_flags;
  function f_edge_values(ow, obp, nw, nbp : integer) return t_edge_values;
  function f_edge_count(app : t_edge_flags) return integer;

  -- The stream --------------------------------------------------------------
  function f_xorshift64(s : t_word) return t_word;
  function f_advance(s : t_word; steps : natural) return t_word;

  -- The domains -------------------------------------------------------------
  constant C_MODE_LO : integer := -32;
  constant C_MODE_HI : integer := 255;
  type t_mode_set is array (C_MODE_LO to C_MODE_HI) of boolean;
  type t_mode_pos is array (C_MODE_LO to C_MODE_HI) of integer;

  function f_valid_arith_modes return t_mode_set;
  function f_valid_round_modes return t_mode_set;
  function f_valid_overflow_modes return t_mode_set;
  function f_mode_count(s : t_mode_set) return integer;
  function f_positions(s : t_mode_set) return t_mode_pos;

  -- The fields --------------------------------------------------------------
  constant C_TOKEN_MAX  : integer := 40;
  constant C_HEX_DIGITS : integer := C_MAX_W / 4;

  function f_hex_digit(c : character) return integer;
  procedure next_token(variable l : inout line; variable tok : out string;
                       variable len : out natural);
  function f_token_image(tok : string; len : natural) return string;
  -- where is the caller's prefix naming the bench and the line, what the
  -- field being read.
  procedure read_field(variable l : inout line; variable v : out integer;
                       constant where : string; constant what : string);
  procedure read_hex(variable l : inout line; variable v : out t_word;
                     constant where : string; constant what : string);
  procedure expect_end(variable l : inout line; constant where : string;
                       constant field : string);

end package tb_wide_pkg;

package body tb_wide_pkg is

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

  -- The six patterns that apply to every width, as an operand of that width.
  function f_corner(width, id : integer) return t_word is
  begin
    case id is
      when 0      => return (others => '0');
      when 1      => return f_pow2(0);
      when 2      => return f_mask(width);
      when 3      => return f_pow2(width - 1);
      when 4      => return f_pow2(width - 1) - 1;
      when others => return f_pow2(width - 1) or f_pow2(0);
    end case;
  end function;

  -- Which catalogue edges apply to a geometry ...
  function f_edge_applies(ow, obp, nw, nbp : integer) return t_edge_flags is
    constant d : integer := obp - nbp;
    variable v : t_edge_flags := (others => false);
  begin
    for id in 0 to C_CORNERS - 1 loop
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
    for id in 0 to C_CORNERS - 1 loop
      v(id) := f_corner(ow, id);
    end loop;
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

  -- Plain xorshift64, which must never be handed a zero state.
  function f_xorshift64(s : t_word) return t_word is
    variable v : t_word := s;
  begin
    assert s /= 0
      report "tb_wide_pkg: the xorshift64 state is zero, which the stream would never leave"
      severity failure;
    v := v xor shift_left(v, 13);
    v := v xor shift_right(v, 7);
    v := v xor shift_left(v, 17);
    return v;
  end function;

  function f_advance(s : t_word; steps : natural) return t_word is
    variable v : t_word := s;
  begin
    for i in 1 to steps loop
      v := f_xorshift64(v);
    end loop;
    return v;
  end function;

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

  function f_hex_digit(c : character) return integer is
  begin
    case c is
      when '0' to '9' => return character'pos(c) - character'pos('0');
      when 'A' to 'F' => return character'pos(c) - character'pos('A') + 10;
      when 'a' to 'f' => return character'pos(c) - character'pos('a') + 10;
      when others     => return -1;
    end case;
  end function;

  -- Fields are read as whitespace-separated tokens, so that a token is
  -- checked whole: hread would take the first 16 digits of a longer token
  -- and leave the rest for the next field.
  procedure next_token(variable l : inout line; variable tok : out string;
                       variable len : out natural) is
    variable c : character;
    variable n : natural := 0;
  begin
    tok := (tok'range => ' ');
    while l /= null and l'length > 0 loop
      exit when l(l'left) /= ' ' and l(l'left) /= HT;
      read(l, c);
    end loop;
    while l /= null and l'length > 0 loop
      exit when l(l'left) = ' ' or l(l'left) = HT;
      read(l, c);
      n := n + 1;
      if n <= tok'length then
        tok(tok'left + n - 1) := c;
      end if;
    end loop;
    len := n;
  end procedure;

  function f_token_image(tok : string; len : natural) return string is
  begin
    if len = 0 then
      return "missing";
    elsif len > tok'length then
      return "'" & tok & "...' (" & integer'image(len) & " characters)";
    end if;
    return "'" & tok(tok'left to tok'left + len - 1) & "' (" & integer'image(len)
         & " characters)";
  end function;

  procedure read_field(variable l : inout line; variable v : out integer;
                       constant where : string; constant what : string) is
    variable tok   : string(1 to C_TOKEN_MAX);
    variable len   : natural;
    variable first : integer := 1;
    variable acc   : integer := 0;
    variable ok    : boolean;
  begin
    next_token(l, tok, len);
    ok := len > 0 and len <= 9;
    if ok and tok(1) = '-' then
      first := 2;
      ok := len >= 2;
    end if;
    if ok then
      for i in first to len loop
        if tok(i) < '0' or tok(i) > '9' then
          ok := false;
          exit;
        end if;
        acc := acc * 10 + character'pos(tok(i)) - character'pos('0');
      end loop;
    end if;
    assert ok
      report where & what & " is " & f_token_image(tok, len)
           & "; it must be a decimal integer of at most 9 characters, separated"
           & " from the next field"
      severity failure;
    if first = 2 then
      acc := -acc;
    end if;
    v := acc;
  end procedure;

  procedure read_hex(variable l : inout line; variable v : out t_word;
                     constant where : string; constant what : string) is
    variable tok : string(1 to C_TOKEN_MAX);
    variable len : natural;
    variable acc : t_word := (others => '0');
    variable ok  : boolean;
  begin
    next_token(l, tok, len);
    ok := len = C_HEX_DIGITS;
    if ok then
      for i in 1 to C_HEX_DIGITS loop
        if f_hex_digit(tok(i)) < 0 then
          ok := false;
          exit;
        end if;
        acc := shift_left(acc, 4) or to_unsigned(f_hex_digit(tok(i)), C_MAX_W);
      end loop;
    end if;
    assert ok
      report where & what & " is " & f_token_image(tok, len) & "; it must be"
           & " exactly " & integer'image(C_HEX_DIGITS) & " hex digits, separated"
           & " from the next field"
      severity failure;
    v := acc;
  end procedure;

  procedure expect_end(variable l : inout line; constant where : string;
                       constant field : string) is
    variable tok : string(1 to C_TOKEN_MAX);
    variable len : natural;
  begin
    next_token(l, tok, len);
    assert len = 0
      report where & "unexpected text " & f_token_image(tok, len) & " after " & field
      severity failure;
  end procedure;

end package body tb_wide_pkg;
