-- SPDX-License-Identifier: Apache-2.0
-- Copyright 2026 LogiMentor
--
-- Generic-domain negative testbench for lm_math_fi_pkg: f_lm_quantize, and the
-- signed helpers f_lm_add_sig and f_lm_sub_sig.
--
-- THIS DESIGN IS EXPECTED TO FAIL, once per case.
--
-- The generics below mirror the rounding and overflow arguments of
-- f_lm_quantize, and the widths of the two operands of each helper. Each helper
-- has a 4-bit result, and its operands default to 4 bits, the widest that is
-- legal. All the defaults are legal. A case is selected by overriding exactly one
-- of them from the command line, for example:
--
--   ghdl -r tb_neg_pkg -g<generic>=<illegal value>
--
-- Run with no override, every value is legal and the guard process reports
-- GENERIC DOMAIN TB COMPLETED. scripts/run_ghdl_generic_domain_tests.py uses
-- that run to prove the defaults really are legal, then uses one run per case
-- to prove each illegal value is rejected.
--
-- These units are deliberately not part of scripts/run_ghdl_tests.py or
-- sim/questasim/run_all.do and must never be added to either.

library ieee;
use ieee.std_logic_1164.all;

library lm_math_fi_lib;
use lm_math_fi_lib.lm_math_fi_pkg.all;

entity tb_neg_pkg is
  generic(
    g_round_mode : natural := C_LM_TRUNC_BITS;
    g_overflow   : natural := C_LM_WRAP;
    g_add_l_w    : natural := 4;
    g_add_r_w    : natural := 4;
    g_sub_l_w    : natural := 4;
    g_sub_r_w    : natural := 4
    );
end entity tb_neg_pkg;

architecture a_tb of tb_neg_pkg is
  signal s_result : std_logic_vector(3 downto 0);
  signal s_sum    : std_logic_vector(3 downto 0);
  signal s_diff   : std_logic_vector(3 downto 0);
begin

  -- Calls the package function directly rather than through an entity, so the
  -- package diagnostic is observed on its own instead of being pre-empted by an
  -- entity-level assertion that would see the same value first.
  s_result <= f_lm_quantize("101101",
                            4, 1, C_LM_UNSIGNED,
                            6, 2, C_LM_UNSIGNED,
                            g_round_mode, g_overflow);

  s_sum  <= f_lm_add_sig((g_add_l_w - 1 downto 0 => '0'), (g_add_r_w - 1 downto 0 => '0'), 4);
  s_diff <= f_lm_sub_sig((g_sub_l_w - 1 downto 0 => '0'), (g_sub_r_w - 1 downto 0 => '0'), 4);

  -- Emitted at the first simulation delta. A case that is supposed to be
  -- rejected by a generic's subtype must never reach this: the design does
  -- not elaborate, so simulation never starts. The runner uses the absence
  -- of this marker as its phase check, independently of anything the
  -- simulator chooses to print.
  proc_started : process
  begin
    report "GENERIC DOMAIN TB STARTED: tb_neg_pkg" severity note;
    wait;
  end process proc_started;

  proc_guard : process
  begin
    wait for 50 ns;
    report "GENERIC DOMAIN TB COMPLETED: tb_neg_pkg" severity note;
    wait;
  end process proc_guard;

end architecture a_tb;
