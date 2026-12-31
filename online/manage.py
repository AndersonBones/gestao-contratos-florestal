#!/usr/bin/env python
"""Aplicação online (Operação de Colheita, Acessos, Apontamento).

Projeto Django separado do app desktop (../core): banco próprio, roda no
domínio da aplicação. Os dados do desktop chegam pela ponte
(../core/services/ponte_online.py). Ver README.md.
"""
import os
import sys


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "servidor.settings")
    from django.core.management import execute_from_command_line
    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
