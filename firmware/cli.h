/* SPDX-License-Identifier: MIT */

/*
 * USB CDC command interface for the cjtagctl firmware.
 *
 * The command set is a contract with the Python host (cjtagctl/link.py);
 * names, arguments and reply text must stay in sync with it.
 */
#ifndef PICO_CJTAG_CLI_H
#define PICO_CJTAG_CLI_H

/* Print the version/state banner and serve commands until reset. */
void cli_run(void);

/* Handle one command line (already read, without the line terminator). */
void cli_handle_line(char *line);

#endif /* PICO_CJTAG_CLI_H */
