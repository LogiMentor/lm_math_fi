-- SPDX-License-Identifier: Apache-2.0
-- Copyright 2026 LogiMentor
--
-- Measures the latency of every entity at pipeline depths 0 to 3 and compares
-- each measurement with two things: the entity's latency function in
-- lm_math_fi_pkg, and the documented latency table written out below as
-- literals. The function check catches an architecture that does not have the
-- latency its function reports; the table check catches a function and an
-- architecture that agree with each other but not with the documentation.
--
-- Measurement: the input is held at A until the output shows A's result, then
-- switched to B just after a falling edge. The latency is the number of rising
-- edges until the output shows B's result; latency 0 is checked before the next
-- rising edge. ce_i is left at its default, '1'.
--
-- lm_math_fi_add_sub is measured on both settings of g_pipeline_input and on
-- its three output branches: an output narrower than the internal result, which
-- goes through lm_math_fi_format; one at least as wide, which goes through
-- lm_math_fi_delay; and a narrower one of an unsigned subtraction, whose signed
-- result the entity quantizes itself.
--
-- A disagreement is reported with severity warning, so that every measurement
-- reports; the summary at the end fails with severity failure if any did.

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library lm_math_fi_lib;
use lm_math_fi_lib.lm_math_fi_pkg.all;

entity tb_latency is
end entity tb_latency;

architecture a_tb of tb_latency is

  constant C_CLK_PERIOD : time := 10 ns;
  constant C_MAX_DEPTH  : natural := 3;
  -- Edges the input is held before switching, and edges waited for B's result
  -- before giving up. Both exceed the largest latency measured here, 4.
  constant C_SETTLE     : natural := 12;
  constant C_NONE       : natural := C_SETTLE + 1;

  -- The documented latency table, indexed by pipeline depth. These are literals
  -- on purpose: they restate the README's module table, not the functions.
  type t_latency_table is array (0 to C_MAX_DEPTH) of natural;
  type t_latency_tables is array (0 to 1) of t_latency_table;
  constant C_DOC_DELAY    : t_latency_table := (0, 1, 2, 3);
  constant C_DOC_FORMAT   : t_latency_table := (0, 1, 2, 3);
  constant C_DOC_MULT     : t_latency_table := (1, 2, 3, 4);
  constant C_DOC_MULT_ADD : t_latency_table := (1, 2, 3, 4);
  -- Indexed by g_pipeline_input, then by g_pipeline_output.
  constant C_DOC_ADD_SUB  : t_latency_tables := ((0, 1, 2, 3), (1, 2, 3, 4));

  -- The add_sub output branches measured: direction, representation, and the
  -- first operand of A and of B. The second operands are 1 and 3, the results
  -- 2 and 5, in every branch.
  type t_branches is array (0 to 2) of natural;
  constant C_ADD_SUB_DIR : t_branches := (C_LM_ADD, C_LM_ADD, C_LM_SUB);
  constant C_ADD_SUB_REP : t_branches := (C_LM_SIGNED, C_LM_SIGNED, C_LM_UNSIGNED);
  constant C_ADD_SUB_A1  : t_branches := (1, 1, 3);
  constant C_ADD_SUB_B1  : t_branches := (2, 2, 8);

  -- One slot per measurement: delay 0-3, format 4-7, mult 8-11, mult_add
  -- 12-15, add_sub 16-39.
  constant C_DELAY_BASE    : natural := 0;
  constant C_FORMAT_BASE   : natural := 4;
  constant C_MULT_BASE     : natural := 8;
  constant C_MULT_ADD_BASE : natural := 12;
  constant C_ADD_SUB_BASE  : natural := 16;
  constant C_MEASUREMENTS  : natural := 40;

  subtype t_slots is std_logic_vector(0 to C_MEASUREMENTS - 1);
  constant C_ALL_SET   : t_slots := (others => '1');
  constant C_NONE_SET  : t_slots := (others => '0');

  signal clk       : std_logic := '0';
  signal s_running : boolean := true;
  signal s_done    : t_slots := (others => '0');
  signal s_bad     : t_slots := (others => '0');

  function f_image(n : natural) return string is
  begin
    if n = C_NONE then
      return "none within " & integer'image(C_SETTLE) & " edges";
    end if;
    return integer'image(n);
  end function;

  -- Hold A until the output shows its result, switch to B, count edges.
  procedure p_measure(signal clk_s  : in std_logic;
                      signal sel    : out std_logic;
                      signal is_a   : in boolean;
                      signal is_b   : in boolean;
                      name          : in string;
                      measured      : out natural) is
  begin
    sel <= '0';
    for i in 1 to C_SETTLE loop
      wait until rising_edge(clk_s);
    end loop;
    wait until falling_edge(clk_s);
    assert is_a
      report "tb_latency: " & name & ": the output never showed the result of the held input"
      severity failure;
    sel <= '1';
    wait for 1 ns;
    if is_b then
      measured := 0;
      return;
    end if;
    for n in 1 to C_SETTLE loop
      wait until rising_edge(clk_s);
      wait for 1 ns;
      if is_b then
        measured := n;
        return;
      end if;
    end loop;
    measured := C_NONE;
  end procedure;

  -- Compare one measurement with the function and the documented table.
  procedure p_judge(name      : in string;
                    measured  : in natural;
                    function_name : in string;
                    function_value : in natural;
                    documented : in natural;
                    signal done : out std_logic;
                    signal bad  : out std_logic) is
    variable v_bad : boolean := false;
  begin
    if measured /= function_value then
      report "tb_latency: " & name & ": measured " & f_image(measured) & ", "
           & function_name & " " & integer'image(function_value)
        severity warning;
      v_bad := true;
    end if;
    if measured /= documented then
      report "tb_latency: " & name & ": measured " & f_image(measured)
           & ", documented table " & integer'image(documented)
        severity warning;
      v_bad := true;
    end if;
    if v_bad then
      bad <= '1';
    end if;
    done <= '1';
  end procedure;

begin

  proc_clk : process
  begin
    while s_running loop
      clk <= '0';
      wait for C_CLK_PERIOD / 2;
      clk <= '1';
      wait for C_CLK_PERIOD / 2;
    end loop;
    wait;
  end process proc_clk;

  -----------------------------------------------------------------------------
  -- lm_math_fi_delay: the output is the input. A = 0x5A, B = 0xA5.
  -----------------------------------------------------------------------------
  gen_delay : for depth in 0 to C_MAX_DEPTH generate
    constant C_NAME : string := "lm_math_fi_delay g_delay=" & integer'image(depth);
    constant C_A    : std_logic_vector(7 downto 0) := x"5A";
    constant C_B    : std_logic_vector(7 downto 0) := x"A5";
    signal s_sel    : std_logic := '0';
    signal s_din    : std_logic_vector(7 downto 0);
    signal s_dout   : std_logic_vector(7 downto 0);
    signal s_is_a   : boolean;
    signal s_is_b   : boolean;
  begin
    s_din <= C_B when s_sel = '1' else C_A;

    inst_dut : entity lm_math_fi_lib.lm_math_fi_delay
      generic map(g_delay => depth, g_data_w => 8)
      port map(clk_i => clk, din_i => s_din, dout_o => s_dout);

    s_is_a <= s_dout = C_A;
    s_is_b <= s_dout = C_B;

    proc_measure : process
      variable v_measured : natural;
    begin
      p_measure(clk, s_sel, s_is_a, s_is_b, C_NAME, v_measured);
      p_judge(C_NAME, v_measured, "f_lm_fi_delay_latency", f_lm_fi_delay_latency(depth),
              C_DOC_DELAY(depth), s_done(C_DELAY_BASE + depth), s_bad(C_DELAY_BASE + depth));
      wait;
    end process proc_measure;
  end generate gen_delay;

  -----------------------------------------------------------------------------
  -- lm_math_fi_format: signed 8-bit integer to the same format, so the output
  -- is the input. A = 0x5A, B = 0xA5.
  -----------------------------------------------------------------------------
  gen_format : for depth in 0 to C_MAX_DEPTH generate
    constant C_NAME : string := "lm_math_fi_format g_pipe_stages=" & integer'image(depth);
    constant C_A    : std_logic_vector(7 downto 0) := x"5A";
    constant C_B    : std_logic_vector(7 downto 0) := x"A5";
    signal s_sel    : std_logic := '0';
    signal s_din    : std_logic_vector(7 downto 0);
    signal s_dout   : std_logic_vector(7 downto 0);
    signal s_is_a   : boolean;
    signal s_is_b   : boolean;
  begin
    s_din <= C_B when s_sel = '1' else C_A;

    inst_dut : entity lm_math_fi_lib.lm_math_fi_format
      generic map(
        g_din_w => 8, g_din_binpnt => 0, g_dout_w => 8, g_dout_binpnt => 0,
        g_pipe_stages => depth, g_round_mode => C_LM_TRUNC_BITS,
        g_overflow => C_LM_WRAP, g_representation => C_LM_SIGNED)
      port map(clk_i => clk, din_i => s_din, dout_o => s_dout);

    s_is_a <= s_dout = C_A;
    s_is_b <= s_dout = C_B;

    proc_measure : process
      variable v_measured : natural;
    begin
      p_measure(clk, s_sel, s_is_a, s_is_b, C_NAME, v_measured);
      p_judge(C_NAME, v_measured, "f_lm_fi_format_latency", f_lm_fi_format_latency(depth),
              C_DOC_FORMAT(depth), s_done(C_FORMAT_BASE + depth), s_bad(C_FORMAT_BASE + depth));
      wait;
    end process proc_measure;
  end generate gen_format;

  -----------------------------------------------------------------------------
  -- lm_math_fi_mult: signed 8 x 8 bits into 16. A = 1 * 1, B = 2 * 3.
  -----------------------------------------------------------------------------
  gen_mult : for depth in 0 to C_MAX_DEPTH generate
    constant C_NAME : string := "lm_math_fi_mult g_pipe_stages=" & integer'image(depth);
    signal s_sel    : std_logic := '0';
    signal s_din1   : std_logic_vector(7 downto 0);
    signal s_din2   : std_logic_vector(7 downto 0);
    signal s_dout   : std_logic_vector(15 downto 0);
    signal s_is_a   : boolean;
    signal s_is_b   : boolean;
  begin
    s_din1 <= std_logic_vector(to_signed(2, 8)) when s_sel = '1' else std_logic_vector(to_signed(1, 8));
    s_din2 <= std_logic_vector(to_signed(3, 8)) when s_sel = '1' else std_logic_vector(to_signed(1, 8));

    inst_dut : entity lm_math_fi_lib.lm_math_fi_mult
      generic map(
        g_din_a_w => 8, g_din_a_binpnt => 0, g_din_b_w => 8, g_din_b_binpnt => 0,
        g_dout_w => 16, g_dout_binpnt => 0, g_round_mode => C_LM_TRUNC_BITS,
        g_din_a_type => C_LM_SIGNED, g_din_b_type => C_LM_SIGNED, g_dout_type => C_LM_SIGNED,
        g_overflow => C_LM_WRAP, g_pipe_stages => depth)
      port map(clk_i => clk, din1_i => s_din1, din2_i => s_din2, dout_o => s_dout);

    s_is_a <= s_dout = std_logic_vector(to_signed(1, 16));
    s_is_b <= s_dout = std_logic_vector(to_signed(6, 16));

    proc_measure : process
      variable v_measured : natural;
    begin
      p_measure(clk, s_sel, s_is_a, s_is_b, C_NAME, v_measured);
      p_judge(C_NAME, v_measured, "f_lm_fi_mult_latency", f_lm_fi_mult_latency(depth),
              C_DOC_MULT(depth), s_done(C_MULT_BASE + depth), s_bad(C_MULT_BASE + depth));
      wait;
    end process proc_measure;
  end generate gen_mult;

  -----------------------------------------------------------------------------
  -- lm_math_fi_mult_add: signed 8 x 8 + 16 bits into 17, the internal sum
  -- width. A = 1 * 1 + 0, B = 2 * 3 + 1.
  -----------------------------------------------------------------------------
  gen_mult_add : for depth in 0 to C_MAX_DEPTH generate
    constant C_NAME : string := "lm_math_fi_mult_add g_pipe_stages=" & integer'image(depth);
    signal s_sel    : std_logic := '0';
    signal s_din1   : std_logic_vector(7 downto 0);
    signal s_din2   : std_logic_vector(7 downto 0);
    signal s_din3   : std_logic_vector(15 downto 0);
    signal s_dout   : std_logic_vector(16 downto 0);
    signal s_is_a   : boolean;
    signal s_is_b   : boolean;
  begin
    s_din1 <= std_logic_vector(to_signed(2, 8)) when s_sel = '1' else std_logic_vector(to_signed(1, 8));
    s_din2 <= std_logic_vector(to_signed(3, 8)) when s_sel = '1' else std_logic_vector(to_signed(1, 8));
    s_din3 <= std_logic_vector(to_signed(1, 16)) when s_sel = '1' else std_logic_vector(to_signed(0, 16));

    inst_dut : entity lm_math_fi_lib.lm_math_fi_mult_add
      generic map(
        g_din_a_w => 8, g_din_a_binpnt => 0, g_din_b_w => 8, g_din_b_binpnt => 0,
        g_din_c_w => 16, g_din_c_binpnt => 0, g_dout_w => 17, g_dout_binpnt => 0,
        g_add_sub => C_LM_ADD, g_round_mode => C_LM_TRUNC_BITS,
        g_representation => C_LM_SIGNED, g_overflow => C_LM_WRAP, g_pipe_stages => depth)
      port map(clk_i => clk, din1_i => s_din1, din2_i => s_din2, din3_i => s_din3, dout_o => s_dout);

    s_is_a <= s_dout = std_logic_vector(to_signed(1, 17));
    s_is_b <= s_dout = std_logic_vector(to_signed(7, 17));

    proc_measure : process
      variable v_measured : natural;
    begin
      p_measure(clk, s_sel, s_is_a, s_is_b, C_NAME, v_measured);
      p_judge(C_NAME, v_measured, "f_lm_fi_mult_add_latency", f_lm_fi_mult_add_latency(depth),
              C_DOC_MULT_ADD(depth), s_done(C_MULT_ADD_BASE + depth), s_bad(C_MULT_ADD_BASE + depth));
      wait;
    end process proc_measure;
  end generate gen_mult_add;

  -----------------------------------------------------------------------------
  -- lm_math_fi_add_sub: signed 8 + 8 bits, whose internal result is 9 bits.
  -- An 8-bit output takes the lm_math_fi_format branch (0), a 9-bit output the
  -- lm_math_fi_delay branch (1). A = 1 + 1, B = 2 + 3. Unsigned 8 - 8 bits into
  -- 8 takes the branch for a signed result (2). A = 3 - 1, B = 8 - 3.
  -----------------------------------------------------------------------------
  gen_add_sub_input : for input in 0 to 1 generate
    gen_add_sub_depth : for depth in 0 to C_MAX_DEPTH generate
      gen_add_sub_branch : for branch in 0 to 2 generate
        constant C_DOUT_W : positive := 8 + branch mod 2;
        constant C_DIR    : natural := C_ADD_SUB_DIR(branch);
        constant C_REP    : natural := C_ADD_SUB_REP(branch);
        constant C_SLOT   : natural := C_ADD_SUB_BASE + input * 12 + depth * 3 + branch;
        constant C_NAME   : string := "lm_math_fi_add_sub g_pipeline_input=" & integer'image(input)
                                    & " g_pipeline_output=" & integer'image(depth)
                                    & " g_dout_w=" & integer'image(C_DOUT_W)
                                    & " g_direction=" & integer'image(C_DIR)
                                    & " g_representation=" & integer'image(C_REP);
        signal s_sel  : std_logic := '0';
        signal s_din1 : std_logic_vector(7 downto 0);
        signal s_din2 : std_logic_vector(7 downto 0);
        signal s_dout : std_logic_vector(C_DOUT_W - 1 downto 0);
        signal s_is_a : boolean;
        signal s_is_b : boolean;
      begin
        s_din1 <= std_logic_vector(to_signed(C_ADD_SUB_B1(branch), 8)) when s_sel = '1'
                  else std_logic_vector(to_signed(C_ADD_SUB_A1(branch), 8));
        s_din2 <= std_logic_vector(to_signed(3, 8)) when s_sel = '1' else std_logic_vector(to_signed(1, 8));

        inst_dut : entity lm_math_fi_lib.lm_math_fi_add_sub
          generic map(
            g_direction => C_DIR, g_representation => C_REP,
            g_pipeline_input => input, g_pipeline_output => depth,
            g_din1_w => 8, g_din1_binpnt => 0, g_din2_w => 8, g_din2_binpnt => 0,
            g_dout_w => C_DOUT_W, g_dout_binpnt => 0, g_round_mode => C_LM_TRUNC_BITS)
          port map(clk_i => clk, din1_i => s_din1, din2_i => s_din2, dout_o => s_dout);

        s_is_a <= s_dout = std_logic_vector(to_signed(2, C_DOUT_W));
        s_is_b <= s_dout = std_logic_vector(to_signed(5, C_DOUT_W));

        proc_measure : process
          variable v_measured : natural;
        begin
          p_measure(clk, s_sel, s_is_a, s_is_b, C_NAME, v_measured);
          p_judge(C_NAME, v_measured, "f_lm_fi_add_sub_latency", f_lm_fi_add_sub_latency(input, depth),
                  C_DOC_ADD_SUB(input)(depth), s_done(C_SLOT), s_bad(C_SLOT));
          wait;
        end process proc_measure;
      end generate gen_add_sub_branch;
    end generate gen_add_sub_depth;
  end generate gen_add_sub_input;

  -----------------------------------------------------------------------------
  -- Summary, once every measurement has reported.
  -----------------------------------------------------------------------------
  proc_summary : process
    variable v_bad : natural := 0;
  begin
    wait until s_done = C_ALL_SET;
    for i in s_bad'range loop
      if s_bad(i) = '1' then
        v_bad := v_bad + 1;
      end if;
    end loop;
    assert s_bad = C_NONE_SET
      report "tb_latency: " & integer'image(v_bad) & " of " & integer'image(C_MEASUREMENTS)
           & " measurements disagree with their function or the documented table"
      severity failure;
    report "TEST PASSED: tb_latency (" & integer'image(C_MEASUREMENTS)
         & " measurements, each against its latency function and the documented table)"
      severity note;
    s_running <= false;
    wait;
  end process proc_summary;

end architecture a_tb;
