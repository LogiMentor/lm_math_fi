-- SPDX-License-Identifier: Apache-2.0
-- Copyright 2026 LogiMentor
--
-- Module Name : lm_math_fi_delay
-- Description : Fixed delay line for std_logic_vector signals.
-- Reset       : No reset port; outputs are valid after the pipeline is filled.

library ieee;
use ieee.std_logic_1164.all;

library lm_math_fi_lib;
use lm_math_fi_lib.lm_math_fi_pkg.all;

entity lm_math_fi_delay is
  generic(
    g_delay  : natural := 1;
    g_data_w : positive := 1
    );
  port(
    clk_i  : in  std_logic;
    ce_i   : in  std_logic := '1';
    din_i  : in  std_logic_vector(g_data_w - 1 downto 0);
    dout_o : out std_logic_vector(g_data_w - 1 downto 0)
    );
end lm_math_fi_delay;

architecture a_rtl of lm_math_fi_delay is
  -- The line below is sized from this constant, so its latency is what
  -- f_lm_fi_delay_latency reports.
  constant C_LATENCY : natural := f_lm_fi_delay_latency(g_delay);
begin

  gen_no_delay : if C_LATENCY = 0 generate
    dout_o <= din_i;
  end generate gen_no_delay;

  gen_unit_delay : if C_LATENCY = 1 generate
    proc_unit_delay : process(clk_i)
    begin
      if rising_edge(clk_i) then
        if ce_i = '1' then
          dout_o <= din_i;
        end if;
      end if;
    end process proc_unit_delay;
  end generate gen_unit_delay;

  gen_delay : if C_LATENCY > 1 generate
    type t_delay_line is array (0 to C_LATENCY - 1) of std_logic_vector(g_data_w - 1 downto 0);
    signal s_delay_line : t_delay_line;
  begin
    proc_delay : process(clk_i)
    begin
      if rising_edge(clk_i) then
        if ce_i = '1' then
          s_delay_line(0) <= din_i;
          for i in 1 to C_LATENCY - 1 loop
            s_delay_line(i) <= s_delay_line(i - 1);
          end loop;
        end if;
      end if;
    end process proc_delay;

    dout_o <= s_delay_line(C_LATENCY - 1);
  end generate gen_delay;

end architecture a_rtl;
