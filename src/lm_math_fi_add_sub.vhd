-- SPDX-License-Identifier: Apache-2.0
-- Copyright 2026 LogiMentor
--
-- Module Name : lm_math_fi_add_sub
-- Description : Fixed-point adder/subtractor.
-- Reset       : No reset port; outputs are valid after the pipeline is filled.

library ieee;
use ieee.std_logic_1164.all;
library lm_math_fi_lib;
use lm_math_fi_lib.lm_math_fi_pkg.all;

entity lm_math_fi_add_sub is
  generic(
    -- C_LM_ADD, C_LM_SUB, or C_LM_ADDSUB with sel_add_i
    g_direction       : natural   := C_LM_ADD;
    -- Numeric representation
    g_representation  : natural   := C_LM_SIGNED;
    -- Optional input register stage: 0 for none, 1 for one stage
    g_pipeline_input  : natural range 0 to 1 := 0;
    -- Number of output register stages
    g_pipeline_output : natural   := 1;
    -- Input 1 width
    g_din1_w          : positive   := 8;
    -- Input 1 binary point
    g_din1_binpnt     : natural   := 2;
    -- Input 2 width
    g_din2_w          : positive   := 8;
    -- Input 2 binary point
    g_din2_binpnt     : natural   := 2;
    -- Output width
    g_dout_w          : positive   := 9;
    -- Output binary point
    g_dout_binpnt     : natural   := 2;
    -- Output rounding mode
    g_round_mode      : natural   := C_LM_TRUNC_BITS;
    -- Overflow style: C_LM_SATURATE or C_LM_WRAP
    g_overflow        : natural   := C_LM_WRAP
    );
  port(
    -- Clock
    clk_i     : in  std_logic;
    -- Clock enable
    ce_i      : in  std_logic := '1';
    -- Dynamic selector used when g_direction = C_LM_ADDSUB
    sel_add_i : in  std_logic := '1';
    -- Input 1
    din1_i    : in  std_logic_vector(g_din1_w - 1 downto 0);
    -- Input 2
    din2_i    : in  std_logic_vector(g_din2_w - 1 downto 0);
    -- Result
    dout_o    : out std_logic_vector(g_dout_w - 1 downto 0)
    );
end lm_math_fi_add_sub;

-------------------------------------------------------------------------------
-- ARCHITECTURE
-------------------------------------------------------------------------------
architecture a_rtl of lm_math_fi_add_sub is

  -- The result is formed exactly and only then quantized into the output format.
  -- An unsigned subtraction can go negative, so an instance that can perform one
  -- holds its result signed.
  function f_res_representation return natural is
  begin
    if g_representation = C_LM_UNSIGNED and g_direction /= C_LM_ADD then
      return C_LM_SIGNED;
    end if;
    return g_representation;
  end function;

  constant C_RES_REPRESENTATION : natural := f_res_representation;

  constant C_RES_BINPNT : natural := f_lm_max(g_din1_binpnt, g_din2_binpnt);

  -- Both operands aligned to C_RES_BINPNT, plus one guard bit for the sum, plus
  -- one sign bit when unsigned operands have a signed result. The guard bit is
  -- still needed then: C_LM_ADDSUB can also form the unsigned sum.
  constant C_RES_W      : natural := f_lm_max(g_din1_w - g_din1_binpnt, g_din2_w - g_din2_binpnt) + C_RES_BINPNT + 1
                                     + boolean'pos(C_RES_REPRESENTATION /= g_representation);

  -- The output stages are what is left of C_LATENCY after the optional input
  -- register, so the entity's latency, on both output branches, is what
  -- f_lm_fi_add_sub_latency reports.
  constant C_LATENCY       : natural := f_lm_fi_add_sub_latency(g_pipeline_input, g_pipeline_output);
  constant C_OUTPUT_STAGES : natural := C_LATENCY - g_pipeline_input;

  signal s_din1_p       : std_logic_vector(din1_i'range);
  signal s_din2_p       : std_logic_vector(din2_i'range);
  signal s_in_add       : std_logic;
  signal s_sel_add_i_p  : std_logic;
  signal s_din1_tmp     : std_logic_vector(C_RES_W - 1 downto 0);
  signal s_din2_tmp     : std_logic_vector(C_RES_W - 1 downto 0);
  signal s_result_inf_p : std_logic_vector(C_RES_W - 1 downto 0);
  signal s_result_tmp   : std_logic_vector(C_RES_W - 1 downto 0);
  signal s_result_q     : std_logic_vector(g_dout_w - 1 downto 0);

begin

  -----------------------------------------------------------------------------
  -- Generic-domain checks
  --
  -- Every condition below depends on generics only, so each is decided once
  -- when the instance starts and never re-evaluated on a clock edge. A failure
  -- here means the generic map is wrong, not that the data was wrong.
  --
  -- g_pipeline_input and the width generics are not checked here: their domains
  -- are contiguous numeric bounds carried by the generics' own subtypes, so an
  -- out-of-domain value is rejected before this point.
  -----------------------------------------------------------------------------
  assert g_direction = C_LM_ADD or g_direction = C_LM_SUB or g_direction = C_LM_ADDSUB
    report "lm_math_fi_add_sub: generic g_direction = " & integer'image(g_direction)
         & " is not a supported value."
         & " Set g_direction to C_LM_ADD (" & integer'image(C_LM_ADD) & ") for a fixed add,"
         & " C_LM_SUB (" & integer'image(C_LM_SUB) & ") for a fixed subtract, or"
         & " C_LM_ADDSUB (" & integer'image(C_LM_ADDSUB) & ") to select at run time with sel_add_i."
    severity failure;

  assert f_lm_valid_representation(g_representation)
    report "lm_math_fi_add_sub: generic g_representation = " & integer'image(g_representation)
         & " is not a supported value."
         & " Set g_representation to " & f_lm_representation_values & "."
    severity failure;

  assert f_lm_valid_round_mode(g_round_mode)
    report "lm_math_fi_add_sub: generic g_round_mode = " & integer'image(g_round_mode)
         & " is not a supported value."
         & " Set g_round_mode to one of " & f_lm_round_mode_values & "."
    severity failure;

  assert f_lm_valid_overflow(g_overflow)
    report "lm_math_fi_add_sub: generic g_overflow = " & integer'image(g_overflow)
         & " is not a supported value."
         & " Set g_overflow to " & f_lm_overflow_values & "."
    severity failure;

  s_in_add <= '1' when g_direction = C_LM_ADD or (g_direction = C_LM_ADDSUB and sel_add_i = '1') else '0';

  gen_no_input_reg : if g_pipeline_input = 0 generate
    s_din1_p      <= din1_i;
    s_din2_p      <= din2_i;
    s_sel_add_i_p <= s_in_add;
  end generate gen_no_input_reg;

  gen_input_reg : if g_pipeline_input > 0 generate
    proc_reg : process(clk_i)
    begin
      if rising_edge(clk_i) then
        if ce_i = '1' then
          s_din1_p      <= din1_i;
          s_din2_p      <= din2_i;
          s_sel_add_i_p <= s_in_add;
        end if;
      end if;
    end process proc_reg;
  end generate gen_input_reg;

  -- Exact: the internal format holds every value of either operand.
  s_din1_tmp <= f_lm_quantize(s_din1_p,
                               C_RES_W, C_RES_BINPNT, C_RES_REPRESENTATION,
                               g_din1_w, g_din1_binpnt, g_representation,
                               g_round_mode, C_LM_WRAP);

  s_din2_tmp <= f_lm_quantize(s_din2_p,
                               C_RES_W, C_RES_BINPNT, C_RES_REPRESENTATION,
                               g_din2_w, g_din2_binpnt, g_representation,
                               g_round_mode, C_LM_WRAP);

  gen_signed : if C_RES_REPRESENTATION = C_LM_SIGNED generate
    s_result_tmp <= f_lm_add_sig(s_din1_tmp, s_din2_tmp, C_RES_W) when s_sel_add_i_p = '1'
    else f_lm_sub_sig(s_din1_tmp, s_din2_tmp, C_RES_W);
  end generate gen_signed;
  -- Only a fixed unsigned add has an unsigned result.
  gen_unsigned : if C_RES_REPRESENTATION = C_LM_UNSIGNED generate
    s_result_tmp <= f_lm_add_uns(s_din1_tmp, s_din2_tmp, C_RES_W);
  end generate gen_unsigned;

  -- An output narrower than the internal result is quantized before the output
  -- registers, a wider one after them, so the registers hold the fewer bits.
  gen_pipe_format : if g_dout_w < C_RES_W and C_RES_REPRESENTATION = g_representation generate
    inst_format_result : entity lm_math_fi_lib.lm_math_fi_format
      generic map(
        g_din_w          => C_RES_W,
        g_din_binpnt     => C_RES_BINPNT,
        g_dout_w         => g_dout_w,
        g_pipe_stages    => C_OUTPUT_STAGES,
        g_dout_binpnt    => g_dout_binpnt,
        g_round_mode     => g_round_mode,
        g_overflow       => g_overflow,
        g_representation => g_representation
      )
      port map(
        clk_i  => clk_i,
        ce_i   => ce_i,
        din_i  => s_result_tmp,
        dout_o => dout_o
      );
  end generate gen_pipe_format;

  -- lm_math_fi_format has one representation for its input and its output, so a
  -- signed result is quantized into the unsigned output here.
  gen_pipe_signed_result : if g_dout_w < C_RES_W and C_RES_REPRESENTATION /= g_representation generate
    s_result_q <= f_lm_quantize(s_result_tmp,
                                 g_dout_w, g_dout_binpnt, g_representation,
                                 C_RES_W, C_RES_BINPNT, C_RES_REPRESENTATION,
                                 g_round_mode, g_overflow);

    inst_out_signed_result : entity lm_math_fi_lib.lm_math_fi_delay
      generic map(
        g_delay  => C_OUTPUT_STAGES,
        g_data_w => g_dout_w
      )
      port map(
        clk_i  => clk_i,
        ce_i   => ce_i,
        din_i  => s_result_q,
        dout_o => dout_o
      );
  end generate gen_pipe_signed_result;

  gen_format_pipe : if g_dout_w >= C_RES_W generate
    inst_out_format : entity lm_math_fi_lib.lm_math_fi_delay
      generic map(
        g_delay  => C_OUTPUT_STAGES,
        g_data_w => C_RES_W
      )
      port map(
        clk_i  => clk_i,
        ce_i   => ce_i,
        din_i  => s_result_tmp,
        dout_o => s_result_inf_p
      );

    dout_o <= f_lm_quantize(s_result_inf_p,
                             g_dout_w, g_dout_binpnt, g_representation,
                             C_RES_W, C_RES_BINPNT, C_RES_REPRESENTATION,
                             g_round_mode, g_overflow);
  end generate gen_format_pipe;

end a_rtl;
