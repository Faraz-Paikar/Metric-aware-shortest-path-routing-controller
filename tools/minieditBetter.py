#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
MiniEdit: a simple network editor for Mininet

This is a simple demonstration of how one might build a
GUI application using Mininet as the network model.

Bob Lantz, April 2010
Gregory Gee, July 2013

Controller icon from http://semlabs.co.uk/
OpenFlow icon from https://www.opennetworking.org/
"""

import json
import math
import os
import re
import sys

from functools import partial
from optparse import OptionParser  # pylint: disable=deprecated-module
from subprocess import call
from sys import exit  # pylint: disable=redefined-builtin

from mininet.log import info, debug, warn, setLogLevel
from mininet.net import Mininet, VERSION
from mininet.util import (netParse, ipAdd, quietRun,
                          buildTopo, custom, customClass)
from mininet.term import makeTerm, cleanUpScreens
from mininet.node import (Controller, RemoteController, NOX, OVSController,
                          CPULimitedHost, Host, Node,
                          OVSSwitch, UserSwitch, IVSSwitch )
from mininet.link import TCLink, Intf, Link
from mininet.cli import CLI
from mininet.moduledeps import moduleDeps
from mininet.topo import SingleSwitchTopo, LinearTopo, SingleSwitchReversedTopo
from mininet.topolib import TreeTopo

# pylint: disable=import-error
if sys.version_info[0] == 2:
    from Tkinter import ( Frame, Label, LabelFrame, Entry, OptionMenu,
                          Checkbutton, Menu, Toplevel, Button, BitmapImage,
                          PhotoImage, Canvas, Scrollbar, Wm, TclError,
                          StringVar, IntVar, E, W, EW, NW, Y, VERTICAL, SOLID,
                          CENTER, RIGHT, LEFT, BOTH, TRUE, FALSE )
    from ttk import Notebook
    import ttk
    from tkMessageBox import showerror, showinfo, askyesno
    import tkFont
    import tkFileDialog
    import tkSimpleDialog
else:
    from tkinter import ( Frame, Label, LabelFrame, Entry, OptionMenu,
                          Checkbutton, Menu, Toplevel, Button, BitmapImage,
                          PhotoImage, Canvas, Scrollbar, Wm, TclError,
                          StringVar, IntVar, E, W, EW, NW, Y, VERTICAL, SOLID,
                          CENTER, RIGHT, LEFT, BOTH, TRUE, FALSE )
    from tkinter.ttk import Notebook
    from tkinter import ttk
    from tkinter.messagebox import showerror, showinfo, askyesno
    from tkinter import font as tkFont
    from tkinter import simpledialog as tkSimpleDialog
    from tkinter import filedialog as tkFileDialog
# someday: from ttk import *
# pylint: enable=import-error


# Miniedit still needs work in order to pass pylint...
# pylint: disable=line-too-long,too-many-branches
# pylint: disable=too-many-statements,attribute-defined-outside-init
# pylint: disable=missing-docstring,too-many-ancestors
# pylint: disable=too-many-nested-blocks,too-many-arguments


MINIEDIT_VERSION = '2.2.0.1'

if 'PYTHONPATH' in os.environ:
    sys.path = os.environ[ 'PYTHONPATH' ].split( ':' ) + sys.path

info( 'MiniEdit running against Mininet '+VERSION, '\n' )
MININET_VERSION = re.sub(r'[^\d\.]', '', VERSION)

TOPODEF = 'none'
TOPOS = { 'minimal': lambda: SingleSwitchTopo( k=2 ),
          'linear': LinearTopo,
          'reversed': SingleSwitchReversedTopo,
          'single': SingleSwitchTopo,
          'none': None,
          'tree': TreeTopo }
CONTROLLERDEF = 'ref'
CONTROLLERS = { 'ref': Controller,
                'ovsc': OVSController,
                'nox': NOX,
                'remote': RemoteController,
                'none': lambda name: None }
LINKDEF = 'default'
LINKS = { 'default': Link,
          'tc': TCLink }
HOSTDEF = 'proc'
HOSTS = { 'proc': Host,
          'rt': custom( CPULimitedHost, sched='rt' ),
          'cfs': custom( CPULimitedHost, sched='cfs' ) }


# ---------------------------------------------------------------------------
# Modern look & feel
# ---------------------------------------------------------------------------

def topologyDir():
    """Where Save/Open start: $MINIEDIT_SAVE_DIR (set by the dashboard), else the
    project's topologies/ folder (this file lives in tools/), else the current folder."""
    here = os.path.dirname( os.path.abspath( __file__ ) )
    for d in ( os.environ.get( 'MINIEDIT_SAVE_DIR', '' ),
               os.path.join( os.path.dirname( here ), 'topologies' ),
               os.path.join( here, 'topologies' ) ):
        if d and os.path.isdir( d ):
            return d
    return os.getcwd()


def windowsPath( path ):
    """How a WSL path looks from Windows Explorer ('' if not under WSL)."""
    path = os.path.abspath( path )
    m = re.match( r'^/mnt/([a-zA-Z])(/.*)?$', path )
    if m:
        return m.group( 1 ).upper() + ':' + ( m.group( 2 ) or '/' ).replace( '/', '\\' )
    distro = os.environ.get( 'WSL_DISTRO_NAME' )
    if distro:
        return '\\\\wsl.localhost\\' + distro + path.replace( '/', '\\' )
    return ''


class Theme( object ):
    "Central palette and fonts for the MiniEdit UI."

    # Surfaces
    appBg = '#000000'
    surface = '#0C0C10'
    canvasBg = '#000000'
    gridMinor = '#0D0D12'
    gridMajor = '#18181F'
    border = '#26262E'
    header = '#09090C'
    headerHover = '#1A1A21'
    headerText = '#F4F4F5'
    headerMuted = '#9A9AA5'

    # Text
    text = '#E6E8EC'
    muted = '#8B8F9A'

    # Accents
    accent = '#3B82F6'
    accentHover = '#2563EB'
    accentSoft = '#10244A'
    hoverSoft = '#1B1D2A'
    success = '#16A34A'
    successHover = '#15803D'
    successSoft = '#0B2E1A'
    danger = '#DC2626'
    dangerHover = '#B91C1C'
    dangerSoft = '#3A1111'
    warning = '#F59E0B'
    warningSoft = '#3A2A08'

    # Links
    dataLink = '#8E96A6'
    controlLink = '#F97316'
    linkWidth = 3
    linkHoverWidth = 5

    # Inputs, scrollbars and interaction states (dark UI)
    inputBg = '#14141A'
    inputBorder = '#34343D'
    neutral = '#34343D'
    thumb = '#34343D'
    thumbHover = '#4B4B57'
    thumbPressed = '#6B6B78'
    hoverRing = '#6B8FD6'
    dragBg = '#16336B'
    dragRing = '#93C5FD'
    lightOff = '#6B7280'
    lightOn = '#22C55E'
    lightDown = '#EF4444'

    family = 'Helvetica'
    mono = 'Courier'
    size = 10

    @classmethod
    def font( cls, delta=0, weight='normal' ):
        return ( cls.family, cls.size + delta, weight )

    @classmethod
    def pickFonts( cls, root ):
        "Choose the nicest UI font that is actually installed."
        try:
            families = set( tkFont.families( root ) )
        except TclError:
            families = set()
        for fam in ( 'Inter', 'Cantarell', 'Ubuntu', 'Noto Sans',
                     'Segoe UI', 'SF Pro Text', 'Helvetica Neue',
                     'DejaVu Sans', 'Liberation Sans', 'Helvetica' ):
            if fam in families:
                cls.family = fam
                break
        for fam in ( 'JetBrains Mono', 'Ubuntu Mono', 'DejaVu Sans Mono',
                     'Noto Sans Mono', 'Consolas', 'Courier' ):
            if fam in families:
                cls.mono = fam
                break

    @classmethod
    def apply( cls, root ):
        "Apply the theme to Tk named fonts, option database and ttk."
        cls.pickFonts( root )
        for name in ( 'TkDefaultFont', 'TkTextFont', 'TkMenuFont',
                      'TkCaptionFont', 'TkTooltipFont', 'TkIconFont' ):
            try:
                tkFont.nametofont( name ).configure( family=cls.family,
                                                     size=cls.size )
            except TclError:
                pass
        try:
            tkFont.nametofont( 'TkHeadingFont' ).configure(
                family=cls.family, size=cls.size, weight='bold' )
            tkFont.nametofont( 'TkFixedFont' ).configure(
                family=cls.mono, size=cls.size )
        except TclError:
            pass

        # Classic Tk widgets (used throughout the dialogs)
        opt = root.option_add
        opt( '*Background', cls.surface )
        opt( '*Foreground', cls.text )
        opt( '*HighlightThickness', 0 )
        opt( '*activeBackground', cls.hoverSoft )
        opt( '*activeForeground', cls.text )
        opt( '*selectBackground', cls.accent )
        opt( '*selectForeground', '#FFFFFF' )
        opt( '*disabledForeground', '#52525B' )
        opt( '*troughColor', cls.appBg )

        opt( '*Button.relief', 'flat' )
        opt( '*Button.borderWidth', 0 )
        opt( '*Button.background', cls.border )
        opt( '*Button.activeBackground', cls.neutral )
        opt( '*Button.padX', 12 )
        opt( '*Button.padY', 5 )
        opt( '*Button.cursor', 'hand2' )

        opt( '*Entry.relief', 'flat' )
        opt( '*Entry.borderWidth', 4 )
        opt( '*Entry.background', cls.inputBg )
        opt( '*Entry.highlightThickness', 1 )
        opt( '*Entry.highlightBackground', cls.inputBorder )
        opt( '*Entry.highlightColor', cls.accent )
        opt( '*Entry.insertBackground', cls.text )
        opt( '*Entry.readonlyBackground', cls.appBg )

        opt( '*Checkbutton.selectColor', cls.accent )
        opt( '*Radiobutton.selectColor', cls.accent )
        opt( '*Text.background', cls.inputBg )
        opt( '*Listbox.background', cls.inputBg )
        opt( '*TCombobox*Listbox.background', cls.inputBg )
        opt( '*TCombobox*Listbox.foreground', cls.text )
        opt( '*TCombobox*Listbox.selectBackground', cls.accent )
        opt( '*Checkbutton.activeBackground', cls.surface )
        opt( '*Radiobutton.activeBackground', cls.surface )

        opt( '*Menubutton.relief', 'flat' )
        opt( '*Menubutton.borderWidth', 0 )
        opt( '*Menubutton.background', cls.appBg )
        opt( '*Menubutton.padX', 10 )
        opt( '*Menubutton.padY', 4 )
        opt( '*Menubutton.highlightThickness', 1 )
        opt( '*Menubutton.highlightBackground', cls.inputBorder )

        opt( '*Menu.relief', 'flat' )
        opt( '*Menu.borderWidth', 1 )
        opt( '*Menu.activeBorderWidth', 0 )
        opt( '*Menu.background', cls.surface )
        opt( '*Menu.activeBackground', cls.accent )
        opt( '*Menu.activeForeground', '#FFFFFF' )
        opt( '*Menu.selectColor', cls.accent )

        opt( '*Labelframe.foreground', cls.muted )
        opt( '*Labelframe.padX', 8 )
        opt( '*Labelframe.padY', 6 )

        opt( '*Scrollbar.relief', 'flat' )
        opt( '*Scrollbar.borderWidth', 0 )
        opt( '*Scrollbar.elementBorderWidth', 0 )
        opt( '*Scrollbar.width', 12 )
        opt( '*Scrollbar.background', cls.thumb )
        opt( '*Scrollbar.activeBackground', cls.thumbHover )

        # Themed (ttk) widgets
        style = ttk.Style( root )
        try:
            style.theme_use( 'clam' )
        except TclError:
            pass
        style.configure( '.', background=cls.surface, foreground=cls.text,
                         font=cls.font(), bordercolor=cls.border,
                         lightcolor=cls.surface, darkcolor=cls.surface,
                         troughcolor=cls.appBg, focuscolor=cls.accent )
        style.configure( 'TNotebook', background=cls.surface,
                         borderwidth=0, tabmargins=( 8, 8, 8, 0 ) )
        style.configure( 'TNotebook.Tab', padding=( 14, 6 ),
                         background=cls.appBg, foreground=cls.muted,
                         borderwidth=0 )
        style.map( 'TNotebook.Tab',
                   background=[ ( 'selected', cls.surface ),
                                ( 'active', cls.hoverSoft ) ],
                   foreground=[ ( 'selected', cls.accent ),
                                ( 'active', cls.text ) ],
                   expand=[ ( 'selected', ( 0, 2, 0, 0 ) ) ] )
        for orient in ( 'Vertical', 'Horizontal' ):
            name = 'Modern.%s.TScrollbar' % orient
            style.configure( name, background=cls.thumb,
                             troughcolor=cls.canvasBg, bordercolor=cls.canvasBg,
                             lightcolor=cls.thumb, darkcolor=cls.thumb,
                             arrowcolor=cls.muted, gripcount=0,
                             relief='flat', borderwidth=0, arrowsize=12 )
            style.map( name, background=[ ( 'active', cls.thumbHover ),
                                          ( 'pressed', cls.thumbPressed ) ] )
        style.configure( 'TEntry', fieldbackground=cls.inputBg,
                         foreground=cls.text, insertcolor=cls.text,
                         bordercolor=cls.inputBorder )
        style.configure( 'TCombobox', fieldbackground=cls.inputBg,
                         background=cls.neutral, foreground=cls.text,
                         arrowcolor=cls.muted, bordercolor=cls.inputBorder )
        style.map( 'TCombobox',
                   fieldbackground=[ ( 'readonly', cls.inputBg ) ],
                   foreground=[ ( 'readonly', cls.text ) ] )


def modernButton( parent, text, command, kind='secondary', **kw ):
    "Flat, colored button. kind: primary|secondary|success|danger|ghost."
    palettes = {
        'primary': ( Theme.accent, '#FFFFFF', Theme.accentHover ),
        'success': ( Theme.success, '#FFFFFF', Theme.successHover ),
        'danger': ( Theme.danger, '#FFFFFF', Theme.dangerHover ),
        'secondary': ( Theme.border, Theme.text, Theme.neutral ),
        'ghost': ( Theme.header, Theme.headerText, Theme.headerHover ),
    }
    bg, fg, hover = palettes.get( kind, palettes[ 'secondary' ] )
    opts = dict( text=text, command=command, bg=bg, fg=fg,
                 activebackground=hover, activeforeground=fg,
                 relief='flat', bd=0, highlightthickness=0,
                 padx=14, pady=6, cursor='hand2',
                 font=Theme.font( 0, 'bold' if kind != 'ghost' else 'normal' ),
                 disabledforeground='#64748B' if kind == 'ghost' else '#E5E7EB' )
    opts.update( kw )
    return Button( parent, **opts )


class InbandController( RemoteController ):
    "RemoteController that ignores checkListening"
    def checkListening( self ):
        "Overridden to do nothing."
        return

class CustomUserSwitch(UserSwitch):
    "Customized UserSwitch"
    def __init__( self, name, dpopts='--no-slicing', **kwargs ):
        UserSwitch.__init__( self, name, **kwargs )
        self.switchIP = None

    def getSwitchIP(self):
        "Return management IP address"
        return self.switchIP

    def setSwitchIP(self, ip):
        "Set management IP address"
        self.switchIP = ip

    def start( self, controllers ):
        "Start and set management IP address"
        # Call superclass constructor
        UserSwitch.start( self, controllers )
        # Set Switch IP address
        if self.switchIP is not None:
            if not self.inNamespace:
                self.cmd( 'ifconfig', self, self.switchIP )
            else:
                self.cmd( 'ifconfig lo', self.switchIP )

class LegacyRouter( Node ):
    "Simple IP router"
    def __init__( self, name, inNamespace=True, **params ):
        Node.__init__( self, name, inNamespace, **params )

    # pylint: disable=arguments-differ
    def config( self, **_params ):
        if self.intfs:
            self.setParam( _params, 'setIP', ip='0.0.0.0' )
        r = Node.config( self, **_params )
        self.cmd('sysctl -w net.ipv4.ip_forward=1')
        return r

class LegacySwitch(OVSSwitch):
    "OVS switch in standalone/bridge mode"
    def __init__( self, name, **params ):
        OVSSwitch.__init__( self, name, failMode='standalone', **params )
        self.switchIP = None

    def getSwitchIP(self):
        "Return management IP address"
        return self.switchIP

    def setSwitchIP(self, ip):
        "Set management IP address (applied when the switch starts)"
        self.switchIP = ip

    def start( self, controllers ):
        "Start and set management IP address"
        OVSSwitch.start( self, controllers )
        if self.switchIP is not None:
            self.cmd( 'ifconfig', self, self.switchIP )

class customOvs(OVSSwitch):
    "Customized OVS switch"

    def __init__( self, name, failMode='secure', datapath='kernel', **params ):
        OVSSwitch.__init__( self, name, failMode=failMode, datapath=datapath,**params )
        self.switchIP = None

    def getSwitchIP(self):
        "Return management IP address"
        return self.switchIP

    def setSwitchIP(self, ip):
        "Set management IP address"
        self.switchIP = ip

    def start( self, controllers ):
        "Start and set management IP address"
        # Call superclass constructor
        OVSSwitch.start( self, controllers )
        # Set Switch IP address
        if self.switchIP is not None:
            self.cmd( 'ifconfig', self, self.switchIP )

class PrefsDialog(tkSimpleDialog.Dialog):
    "Preferences dialog"

    def __init__(self, parent, title, prefDefaults):

        self.prefValues = prefDefaults

        tkSimpleDialog.Dialog.__init__(self, parent, title)

    def body(self, master):
        "Create dialog body"
        self.rootFrame = master
        self.leftfieldFrame = Frame(self.rootFrame, padx=5, pady=5)
        self.leftfieldFrame.grid(row=0, column=0, sticky='nswe', columnspan=2)
        self.rightfieldFrame = Frame(self.rootFrame, padx=5, pady=5)
        self.rightfieldFrame.grid(row=0, column=2, sticky='nswe', columnspan=2)

        # Field for Base IP
        Label(self.leftfieldFrame, text="IP Base:").grid(row=0, sticky=E)
        self.ipEntry = Entry(self.leftfieldFrame)
        self.ipEntry.grid(row=0, column=1)
        ipBase =  self.prefValues['ipBase']
        self.ipEntry.insert(0, ipBase)

        # Selection of terminal type
        Label(self.leftfieldFrame, text="Default Terminal:").grid(row=1, sticky=E)
        self.terminalVar = StringVar(self.leftfieldFrame)
        self.terminalOption = OptionMenu(self.leftfieldFrame, self.terminalVar, "xterm", "gterm")
        self.terminalOption.grid(row=1, column=1, sticky=W)
        terminalType = self.prefValues['terminalType']
        self.terminalVar.set(terminalType)

        # Field for CLI
        Label(self.leftfieldFrame, text="Start CLI:").grid(row=2, sticky=E)
        self.cliStart = IntVar()
        self.cliButton = Checkbutton(self.leftfieldFrame, variable=self.cliStart)
        self.cliButton.grid(row=2, column=1, sticky=W)
        if self.prefValues['startCLI'] == '0':
            self.cliButton.deselect()
        else:
            self.cliButton.select()

        # Selection of switch type
        Label(self.leftfieldFrame, text="Default Switch:").grid(row=3, sticky=E)
        self.switchType = StringVar(self.leftfieldFrame)
        self.switchTypeMenu = OptionMenu(self.leftfieldFrame, self.switchType, "Open vSwitch Kernel Mode", "Indigo Virtual Switch", "Userspace Switch", "Userspace Switch inNamespace")
        self.switchTypeMenu.grid(row=3, column=1, sticky=W)
        switchTypePref = self.prefValues['switchType']
        if switchTypePref == 'ivs':
            self.switchType.set("Indigo Virtual Switch")
        elif switchTypePref == 'userns':
            self.switchType.set("Userspace Switch inNamespace")
        elif switchTypePref == 'user':
            self.switchType.set("Userspace Switch")
        else:
            self.switchType.set("Open vSwitch Kernel Mode")


        # Fields for OVS OpenFlow version
        ovsFrame= LabelFrame(self.leftfieldFrame, text='Open vSwitch', padx=5, pady=5)
        ovsFrame.grid(row=4, column=0, columnspan=2, sticky=EW)
        Label(ovsFrame, text="OpenFlow 1.0:").grid(row=0, sticky=E)
        Label(ovsFrame, text="OpenFlow 1.1:").grid(row=1, sticky=E)
        Label(ovsFrame, text="OpenFlow 1.2:").grid(row=2, sticky=E)
        Label(ovsFrame, text="OpenFlow 1.3:").grid(row=3, sticky=E)

        self.ovsOf10 = IntVar()
        self.covsOf10 = Checkbutton(ovsFrame, variable=self.ovsOf10)
        self.covsOf10.grid(row=0, column=1, sticky=W)
        if self.prefValues['openFlowVersions']['ovsOf10'] == '0':
            self.covsOf10.deselect()
        else:
            self.covsOf10.select()

        self.ovsOf11 = IntVar()
        self.covsOf11 = Checkbutton(ovsFrame, variable=self.ovsOf11)
        self.covsOf11.grid(row=1, column=1, sticky=W)
        if self.prefValues['openFlowVersions']['ovsOf11'] == '0':
            self.covsOf11.deselect()
        else:
            self.covsOf11.select()

        self.ovsOf12 = IntVar()
        self.covsOf12 = Checkbutton(ovsFrame, variable=self.ovsOf12)
        self.covsOf12.grid(row=2, column=1, sticky=W)
        if self.prefValues['openFlowVersions']['ovsOf12'] == '0':
            self.covsOf12.deselect()
        else:
            self.covsOf12.select()

        self.ovsOf13 = IntVar()
        self.covsOf13 = Checkbutton(ovsFrame, variable=self.ovsOf13)
        self.covsOf13.grid(row=3, column=1, sticky=W)
        if self.prefValues['openFlowVersions']['ovsOf13'] == '0':
            self.covsOf13.deselect()
        else:
            self.covsOf13.select()

        # Field for DPCTL listen port
        Label(self.leftfieldFrame, text="dpctl port:").grid(row=5, sticky=E)
        self.dpctlEntry = Entry(self.leftfieldFrame)
        self.dpctlEntry.grid(row=5, column=1)
        if 'dpctl' in self.prefValues:
            self.dpctlEntry.insert(0, self.prefValues['dpctl'])

        # sFlow
        sflowValues = self.prefValues['sflow']
        self.sflowFrame= LabelFrame(self.rightfieldFrame, text='sFlow Profile for Open vSwitch', padx=5, pady=5)
        self.sflowFrame.grid(row=0, column=0, columnspan=2, sticky=EW)

        Label(self.sflowFrame, text="Target:").grid(row=0, sticky=E)
        self.sflowTarget = Entry(self.sflowFrame)
        self.sflowTarget.grid(row=0, column=1)
        self.sflowTarget.insert(0, sflowValues['sflowTarget'])

        Label(self.sflowFrame, text="Sampling:").grid(row=1, sticky=E)
        self.sflowSampling = Entry(self.sflowFrame)
        self.sflowSampling.grid(row=1, column=1)
        self.sflowSampling.insert(0, sflowValues['sflowSampling'])

        Label(self.sflowFrame, text="Header:").grid(row=2, sticky=E)
        self.sflowHeader = Entry(self.sflowFrame)
        self.sflowHeader.grid(row=2, column=1)
        self.sflowHeader.insert(0, sflowValues['sflowHeader'])

        Label(self.sflowFrame, text="Polling:").grid(row=3, sticky=E)
        self.sflowPolling = Entry(self.sflowFrame)
        self.sflowPolling.grid(row=3, column=1)
        self.sflowPolling.insert(0, sflowValues['sflowPolling'])

        # NetFlow
        nflowValues = self.prefValues['netflow']
        self.nFrame= LabelFrame(self.rightfieldFrame, text='NetFlow Profile for Open vSwitch', padx=5, pady=5)
        self.nFrame.grid(row=1, column=0, columnspan=2, sticky=EW)

        Label(self.nFrame, text="Target:").grid(row=0, sticky=E)
        self.nflowTarget = Entry(self.nFrame)
        self.nflowTarget.grid(row=0, column=1)
        self.nflowTarget.insert(0, nflowValues['nflowTarget'])

        Label(self.nFrame, text="Active Timeout:").grid(row=1, sticky=E)
        self.nflowTimeout = Entry(self.nFrame)
        self.nflowTimeout.grid(row=1, column=1)
        self.nflowTimeout.insert(0, nflowValues['nflowTimeout'])

        Label(self.nFrame, text="Add ID to Interface:").grid(row=2, sticky=E)
        self.nflowAddId = IntVar()
        self.nflowAddIdButton = Checkbutton(self.nFrame, variable=self.nflowAddId)
        self.nflowAddIdButton.grid(row=2, column=1, sticky=W)
        if nflowValues['nflowAddId'] == '0':
            self.nflowAddIdButton.deselect()
        else:
            self.nflowAddIdButton.select()

        # initial focus
        return self.ipEntry

    def apply(self):
        ipBase = self.ipEntry.get()
        terminalType = self.terminalVar.get()
        startCLI = str(self.cliStart.get())
        sw = self.switchType.get()
        dpctl = self.dpctlEntry.get()

        ovsOf10 = str(self.ovsOf10.get())
        ovsOf11 = str(self.ovsOf11.get())
        ovsOf12 = str(self.ovsOf12.get())
        ovsOf13 = str(self.ovsOf13.get())

        sflowValues = {'sflowTarget':self.sflowTarget.get(),
                       'sflowSampling':self.sflowSampling.get(),
                       'sflowHeader':self.sflowHeader.get(),
                       'sflowPolling':self.sflowPolling.get()}
        nflowvalues = {'nflowTarget':self.nflowTarget.get(),
                       'nflowTimeout':self.nflowTimeout.get(),
                       'nflowAddId':str(self.nflowAddId.get())}
        self.result = {'ipBase':ipBase,
                       'terminalType':terminalType,
                       'dpctl':dpctl,
                       'sflow':sflowValues,
                       'netflow':nflowvalues,
                       'startCLI':startCLI}
        if sw == 'Indigo Virtual Switch':
            self.result['switchType'] = 'ivs'
        elif sw == 'Userspace Switch':
            self.result['switchType'] = 'user'
        elif sw == 'Userspace Switch inNamespace':
            self.result['switchType'] = 'userns'
        else:
            self.result['switchType'] = 'ovs'

        self.ovsOk = True
        if ovsOf11 == "1":
            ovsVer = self.getOvsVersion()
        if ovsOf12 == "1" or ovsOf13 == "1":
            ovsVer = self.getOvsVersion()

        if self.ovsOk:
            self.result['openFlowVersions']={'ovsOf10':ovsOf10,
                                             'ovsOf11':ovsOf11,
                                             'ovsOf12':ovsOf12,
                                             'ovsOf13':ovsOf13}
        else:
            self.result = None

    @staticmethod
    def getOvsVersion():
        "Return OVS version"
        outp = quietRun("ovs-vsctl --version")
        r = r'ovs-vsctl \(Open vSwitch\) (.*)'
        m = re.search(r, outp)
        if m is None:
            warn( 'Version check failed' )
            return None
        else:
            info( 'Open vSwitch version is '+m.group(1), '\n' )
            return m.group(1)


class CustomDialog(object):

    # TODO: Fix button placement and Title and window focus lock
    def __init__(self, master, _title):
        self.top=Toplevel(master, bg=Theme.surface)
        self.top.title(_title)
        try:
            self.top.transient(master.winfo_toplevel())
        except TclError:
            pass
        self.top.columnconfigure(0, weight=1)
        self.top.rowconfigure(0, weight=1)

        self.bodyFrame = Frame(self.top, padx=12, pady=10)
        self.bodyFrame.grid(row=0, column=0, sticky='nswe')
        self.body(self.bodyFrame)

        #return self.b # initial focus
        Frame(self.top, height=1, bg=Theme.border).grid(row=1, column=0, sticky='ew')
        buttonFrame = Frame(self.top, bg=Theme.appBg, padx=12, pady=10)
        buttonFrame.grid(row=2 , column=0, sticky='nswe')

        canlceButton = modernButton(buttonFrame, 'Cancel', self.cancelAction,
                                    kind='secondary', width=8)
        canlceButton.pack(side=RIGHT)
        okButton = modernButton(buttonFrame, 'OK', self.okAction,
                                kind='primary', width=8)
        okButton.pack(side=RIGHT, padx=(0, 8))

        self.top.bind('<Return>', lambda _e: self.okAction())
        self.top.bind('<Escape>', lambda _e: self.cancelAction())

    def body(self, master):
        self.rootFrame = master

    def apply(self):
        self.top.destroy()

    def cancelAction(self):
        self.top.destroy()

    def okAction(self):
        self.apply()
        self.top.destroy()

class HostDialog(CustomDialog):

    def __init__(self, master, title, prefDefaults):

        self.prefValues = prefDefaults
        self.result = None

        CustomDialog.__init__(self, master, title)

    def body(self, master):
        self.rootFrame = master
        n = Notebook(self.rootFrame)
        self.propFrame = Frame(n)
        self.vlanFrame = Frame(n)
        self.interfaceFrame = Frame(n)
        self.mountFrame = Frame(n)
        n.add(self.propFrame, text='Properties')
        n.add(self.vlanFrame, text='VLAN Interfaces')
        n.add(self.interfaceFrame, text='External Interfaces')
        n.add(self.mountFrame, text='Private Directories')
        n.pack()

        ### TAB 1
        # Field for Hostname
        Label(self.propFrame, text="Hostname:").grid(row=0, sticky=E)
        self.hostnameEntry = Entry(self.propFrame)
        self.hostnameEntry.grid(row=0, column=1)
        if 'hostname' in self.prefValues:
            self.hostnameEntry.insert(0, self.prefValues['hostname'])

        # Field for Switch IP
        Label(self.propFrame, text="IP Address:").grid(row=1, sticky=E)
        self.ipEntry = Entry(self.propFrame)
        self.ipEntry.grid(row=1, column=1)
        if 'ip' in self.prefValues:
            self.ipEntry.insert(0, self.prefValues['ip'])

        # Field for default route
        Label(self.propFrame, text="Default Route:").grid(row=2, sticky=E)
        self.routeEntry = Entry(self.propFrame)
        self.routeEntry.grid(row=2, column=1)
        if 'defaultRoute' in self.prefValues:
            self.routeEntry.insert(0, self.prefValues['defaultRoute'])

        # Field for CPU
        Label(self.propFrame, text="Amount CPU:").grid(row=3, sticky=E)
        self.cpuEntry = Entry(self.propFrame)
        self.cpuEntry.grid(row=3, column=1)
        if 'cpu' in self.prefValues:
            self.cpuEntry.insert(0, str(self.prefValues['cpu']))
        # Selection of Scheduler
        if 'sched' in self.prefValues:
            sched =  self.prefValues['sched']
        else:
            sched = 'host'
        self.schedVar = StringVar(self.propFrame)
        self.schedOption = OptionMenu(self.propFrame, self.schedVar, "host", "cfs", "rt")
        self.schedOption.grid(row=3, column=2, sticky=W)
        self.schedVar.set(sched)

        # Selection of Cores
        Label(self.propFrame, text="Cores:").grid(row=4, sticky=E)
        self.coreEntry = Entry(self.propFrame)
        self.coreEntry.grid(row=4, column=1)
        if 'cores' in self.prefValues:
            self.coreEntry.insert(1, self.prefValues['cores'])

        # Start command
        Label(self.propFrame, text="Start Command:").grid(row=5, sticky=E)
        self.startEntry = Entry(self.propFrame)
        self.startEntry.grid(row=5, column=1, sticky='nswe', columnspan=3)
        if 'startCommand' in self.prefValues:
            self.startEntry.insert(0, str(self.prefValues['startCommand']))
        # Stop command
        Label(self.propFrame, text="Stop Command:").grid(row=6, sticky=E)
        self.stopEntry = Entry(self.propFrame)
        self.stopEntry.grid(row=6, column=1, sticky='nswe', columnspan=3)
        if 'stopCommand' in self.prefValues:
            self.stopEntry.insert(0, str(self.prefValues['stopCommand']))

        ### TAB 2
        # External Interfaces
        self.externalInterfaces = 0
        Label(self.interfaceFrame, text="External Interface:").grid(row=0, column=0, sticky=E)
        self.b = Button( self.interfaceFrame, text='Add', command=self.addInterface)
        self.b.grid(row=0, column=1)

        self.interfaceFrame = VerticalScrolledTable(self.interfaceFrame, rows=0, columns=1, title='External Interfaces')
        self.interfaceFrame.grid(row=1, column=0, sticky='nswe', columnspan=2)
        self.tableFrame = self.interfaceFrame.interior
        self.tableFrame.addRow(value=['Interface Name'], readonly=True)

        # Add defined interfaces
        externalInterfaces = []
        if 'externalInterfaces' in self.prefValues:
            externalInterfaces = self.prefValues['externalInterfaces']

        for externalInterface in externalInterfaces:
            self.tableFrame.addRow(value=[externalInterface])

        ### TAB 3
        # VLAN Interfaces
        self.vlanInterfaces = 0
        Label(self.vlanFrame, text="VLAN Interface:").grid(row=0, column=0, sticky=E)
        self.vlanButton = Button( self.vlanFrame, text='Add', command=self.addVlanInterface)
        self.vlanButton.grid(row=0, column=1)

        self.vlanFrame = VerticalScrolledTable(self.vlanFrame, rows=0, columns=2, title='VLAN Interfaces')
        self.vlanFrame.grid(row=1, column=0, sticky='nswe', columnspan=2)
        self.vlanTableFrame = self.vlanFrame.interior
        self.vlanTableFrame.addRow(value=['IP Address','VLAN ID'], readonly=True)

        vlanInterfaces = []
        if 'vlanInterfaces' in self.prefValues:
            vlanInterfaces = self.prefValues['vlanInterfaces']
        for vlanInterface in vlanInterfaces:
            self.vlanTableFrame.addRow(value=vlanInterface)

        ### TAB 4
        # Private Directories
        self.privateDirectories = 0
        Label(self.mountFrame, text="Private Directory:").grid(row=0, column=0, sticky=E)
        self.mountButton = Button( self.mountFrame, text='Add', command=self.addDirectory)
        self.mountButton.grid(row=0, column=1)

        self.mountFrame = VerticalScrolledTable(self.mountFrame, rows=0, columns=2, title='Directories')
        self.mountFrame.grid(row=1, column=0, sticky='nswe', columnspan=2)
        self.mountTableFrame = self.mountFrame.interior
        self.mountTableFrame.addRow(value=['Mount','Persistent Directory'], readonly=True)

        directoryList = []
        if 'privateDirectory' in self.prefValues:
            directoryList = self.prefValues['privateDirectory']
        for privateDir in directoryList:
            if isinstance( privateDir, tuple ):
                self.mountTableFrame.addRow(value=privateDir)
            else:
                self.mountTableFrame.addRow(value=[privateDir,''])


    def addDirectory( self ):
        self.mountTableFrame.addRow()

    def addVlanInterface( self ):
        self.vlanTableFrame.addRow()

    def addInterface( self ):
        self.tableFrame.addRow()

    def apply(self):
        externalInterfaces = []
        for row in range(self.tableFrame.rows):
            if (len(self.tableFrame.get(row, 0)) > 0 and
                row > 0):
                externalInterfaces.append(self.tableFrame.get(row, 0))
        vlanInterfaces = []
        for row in range(self.vlanTableFrame.rows):
            if (len(self.vlanTableFrame.get(row, 0)) > 0 and
                len(self.vlanTableFrame.get(row, 1)) > 0 and
                row > 0):
                vlanInterfaces.append([self.vlanTableFrame.get(row, 0), self.vlanTableFrame.get(row, 1)])
        privateDirectories = []
        for row in range(self.mountTableFrame.rows):
            if len(self.mountTableFrame.get(row, 0)) > 0 and row > 0:
                if len(self.mountTableFrame.get(row, 1)) > 0:
                    privateDirectories.append((self.mountTableFrame.get(row, 0), self.mountTableFrame.get(row, 1)))
                else:
                    privateDirectories.append(self.mountTableFrame.get(row, 0))

        results = {'cpu': self.cpuEntry.get(),
                   'cores':self.coreEntry.get(),
                   'sched':self.schedVar.get(),
                   'hostname':self.hostnameEntry.get(),
                   'ip':self.ipEntry.get(),
                   'defaultRoute':self.routeEntry.get(),
                   'startCommand':self.startEntry.get(),
                   'stopCommand':self.stopEntry.get(),
                   'privateDirectory':privateDirectories,
                   'externalInterfaces':externalInterfaces,
                   'vlanInterfaces':vlanInterfaces}
        self.result = results

class SwitchDialog(CustomDialog):

    def __init__(self, master, title, prefDefaults):

        self.prefValues = prefDefaults
        self.result = None
        CustomDialog.__init__(self, master, title)

    def body(self, master):
        self.rootFrame = master
        self.leftfieldFrame = Frame(self.rootFrame)
        self.rightfieldFrame = Frame(self.rootFrame)
        self.leftfieldFrame.grid(row=0, column=0, sticky='nswe')
        self.rightfieldFrame.grid(row=0, column=1, sticky='nswe')

        rowCount = 0
        externalInterfaces = []
        if 'externalInterfaces' in self.prefValues:
            externalInterfaces = self.prefValues['externalInterfaces']

        # Field for Hostname
        Label(self.leftfieldFrame, text="Hostname:").grid(row=rowCount, sticky=E)
        self.hostnameEntry = Entry(self.leftfieldFrame)
        self.hostnameEntry.grid(row=rowCount, column=1)
        self.hostnameEntry.insert(0, self.prefValues['hostname'])
        rowCount+=1

        # Field for DPID
        Label(self.leftfieldFrame, text="DPID:").grid(row=rowCount, sticky=E)
        self.dpidEntry = Entry(self.leftfieldFrame)
        self.dpidEntry.grid(row=rowCount, column=1)
        if 'dpid' in self.prefValues:
            self.dpidEntry.insert(0, self.prefValues['dpid'])
        rowCount+=1

        # Field for Netflow
        Label(self.leftfieldFrame, text="Enable NetFlow:").grid(row=rowCount, sticky=E)
        self.nflow = IntVar()
        self.nflowButton = Checkbutton(self.leftfieldFrame, variable=self.nflow)
        self.nflowButton.grid(row=rowCount, column=1, sticky=W)
        if 'netflow' in self.prefValues:
            if self.prefValues['netflow'] == '0':
                self.nflowButton.deselect()
            else:
                self.nflowButton.select()
        else:
            self.nflowButton.deselect()
        rowCount+=1

        # Field for sflow
        Label(self.leftfieldFrame, text="Enable sFlow:").grid(row=rowCount, sticky=E)
        self.sflow = IntVar()
        self.sflowButton = Checkbutton(self.leftfieldFrame, variable=self.sflow)
        self.sflowButton.grid(row=rowCount, column=1, sticky=W)
        if 'sflow' in self.prefValues:
            if self.prefValues['sflow'] == '0':
                self.sflowButton.deselect()
            else:
                self.sflowButton.select()
        else:
            self.sflowButton.deselect()
        rowCount+=1

        # Selection of switch type
        Label(self.leftfieldFrame, text="Switch Type:").grid(row=rowCount, sticky=E)
        self.switchType = StringVar(self.leftfieldFrame)
        self.switchTypeMenu = OptionMenu(self.leftfieldFrame, self.switchType, "Default", "Open vSwitch Kernel Mode", "Indigo Virtual Switch", "Userspace Switch", "Userspace Switch inNamespace")
        self.switchTypeMenu.grid(row=rowCount, column=1, sticky=W)
        if 'switchType' in self.prefValues:
            switchTypePref = self.prefValues['switchType']
            if switchTypePref == 'ivs':
                self.switchType.set("Indigo Virtual Switch")
            elif switchTypePref == 'userns':
                self.switchType.set("Userspace Switch inNamespace")
            elif switchTypePref == 'user':
                self.switchType.set("Userspace Switch")
            elif switchTypePref == 'ovs':
                self.switchType.set("Open vSwitch Kernel Mode")
            else:
                self.switchType.set("Default")
        else:
            self.switchType.set("Default")
        rowCount+=1

        # Field for Switch IP
        Label(self.leftfieldFrame, text="IP Address:").grid(row=rowCount, sticky=E)
        self.ipEntry = Entry(self.leftfieldFrame)
        self.ipEntry.grid(row=rowCount, column=1)
        if 'switchIP' in self.prefValues:
            self.ipEntry.insert(0, self.prefValues['switchIP'])
        rowCount+=1

        # Field for DPCTL port
        Label(self.leftfieldFrame, text="DPCTL port:").grid(row=rowCount, sticky=E)
        self.dpctlEntry = Entry(self.leftfieldFrame)
        self.dpctlEntry.grid(row=rowCount, column=1)
        if 'dpctl' in self.prefValues:
            self.dpctlEntry.insert(0, self.prefValues['dpctl'])
        rowCount+=1

        # External Interfaces
        Label(self.rightfieldFrame, text="External Interface:").grid(row=0, sticky=E)
        self.b = Button( self.rightfieldFrame, text='Add', command=self.addInterface)
        self.b.grid(row=0, column=1)

        self.interfaceFrame = VerticalScrolledTable(self.rightfieldFrame, rows=0, columns=1, title='External Interfaces')
        self.interfaceFrame.grid(row=1, column=0, sticky='nswe', columnspan=2)
        self.tableFrame = self.interfaceFrame.interior

        # Add defined interfaces
        for externalInterface in externalInterfaces:
            self.tableFrame.addRow(value=[externalInterface])

        self.commandFrame = Frame(self.rootFrame)
        self.commandFrame.grid(row=1, column=0, sticky='nswe', columnspan=2)
        self.commandFrame.columnconfigure(1, weight=1)
        # Start command
        Label(self.commandFrame, text="Start Command:").grid(row=0, column=0, sticky=W)
        self.startEntry = Entry(self.commandFrame)
        self.startEntry.grid(row=0, column=1,  sticky='nsew')
        if 'startCommand' in self.prefValues:
            self.startEntry.insert(0, str(self.prefValues['startCommand']))
        # Stop command
        Label(self.commandFrame, text="Stop Command:").grid(row=1, column=0, sticky=W)
        self.stopEntry = Entry(self.commandFrame)
        self.stopEntry.grid(row=1, column=1, sticky='nsew')
        if 'stopCommand' in self.prefValues:
            self.stopEntry.insert(0, str(self.prefValues['stopCommand']))

    def addInterface( self ):
        self.tableFrame.addRow()

    def defaultDpid( self, name):
        "Derive dpid from switch name, s1 -> 1"
        assert self  # satisfy pylint and allow contextual override
        try:
            dpid = int( re.findall( r'\d+', name )[ 0 ] )
            dpid = hex( dpid )[ 2: ]
            return dpid
        except IndexError:
            return None
            #raise Exception( 'Unable to derive default datapath ID - '
            #                 'please either specify a dpid or use a '
            #                 'canonical switch name such as s23.' )

    def apply(self):
        externalInterfaces = []
        for row in range(self.tableFrame.rows):
            # debug( 'Interface is ' + self.tableFrame.get(row, 0), '\n' )
            if len(self.tableFrame.get(row, 0)) > 0:
                externalInterfaces.append(self.tableFrame.get(row, 0))

        dpid = self.dpidEntry.get()
        if (self.defaultDpid(self.hostnameEntry.get()) is None
           and len(dpid) == 0):
            showerror(title="Error",
                          message= 'Unable to derive default datapath ID - '
                             'please either specify a DPID or use a '
                             'canonical switch name such as s23.' )


        results = {'externalInterfaces':externalInterfaces,
                   'hostname':self.hostnameEntry.get(),
                   'dpid':dpid,
                   'startCommand':self.startEntry.get(),
                   'stopCommand':self.stopEntry.get(),
                   'sflow':str(self.sflow.get()),
                   'netflow':str(self.nflow.get()),
                   'dpctl':self.dpctlEntry.get(),
                   'switchIP':self.ipEntry.get()}
        sw = self.switchType.get()
        if sw == 'Indigo Virtual Switch':
            results['switchType'] = 'ivs'
        elif sw == 'Userspace Switch inNamespace':
            results['switchType'] = 'userns'
        elif sw == 'Userspace Switch':
            results['switchType'] = 'user'
        elif sw == 'Open vSwitch Kernel Mode':
            results['switchType'] = 'ovs'
        else:
            results['switchType'] = 'default'
        self.result = results


def validIPv4( text, prefix=None ):
    """Check a dotted-quad IPv4 address.
       prefix=True requires a /length, False forbids one, None allows both."""
    match = re.match( r'^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?:/(\d{1,2}))?$',
                      text )
    if not match:
        return False
    if any( int( octet ) > 255 for octet in match.groups()[ :4 ] ):
        return False
    plen = match.group( 5 )
    if plen is None:
        return prefix is not True
    return prefix is not False and int( plen ) <= 32


class LegacyNodeDialog(CustomDialog):
    """Shared plumbing for the router and L2 switch dialogs:
       validation before closing, plus helpers for the table tabs."""

    def __init__(self, master, title, prefDefaults, neighbors=None):
        self.prefValues = prefDefaults
        self.neighbors = neighbors or []
        self.result = None
        CustomDialog.__init__(self, master, title)

    def validate(self):
        "Return an error message, or None when the entries are acceptable."
        return None

    def okAction(self):
        problem = self.validate()
        if problem:
            showerror(title='Error', message=problem, parent=self.top)
            return
        self.apply()
        self.top.destroy()

    @staticmethod
    def hint( parent, text ):
        "A wrapped help label"
        return Label( parent, text=text, justify=LEFT, wraplength=380 )

    @staticmethod
    def makeTable( parent, title, headings ):
        "Scrollable table whose first row holds read-only column headings"
        table = VerticalScrolledTable( parent, rows=0, columns=len( headings ),
                                       title=title )
        table.grid( row=1, column=0, sticky='nswe', columnspan=2 )
        interior = table.interior
        interior.addRow( value=headings, readonly=True )
        return interior

    @staticmethod
    def tableRows( table ):
        "Yield each data row (header skipped) as a list of stripped strings"
        for row in range( 1, table.rows ):
            yield [ table.get( row, col ).strip() for col in range( table.columns ) ]

    def commandFields( self, frame, row ):
        "Start/Stop command entries on rows row and row+1"
        Label(frame, text="Start Command:").grid(row=row, sticky=E)
        self.startEntry = Entry(frame)
        self.startEntry.grid(row=row, column=1, sticky='we')
        self.startEntry.insert(0, str(self.prefValues.get('startCommand', '')))
        Label(frame, text="Stop Command:").grid(row=row + 1, sticky=E)
        self.stopEntry = Entry(frame)
        self.stopEntry.grid(row=row + 1, column=1, sticky='we')
        self.stopEntry.insert(0, str(self.prefValues.get('stopCommand', '')))
        frame.columnconfigure(1, weight=1)

    def externalTab( self, frame ):
        "External interfaces tab (same behaviour as hosts and switches)"
        Label(frame, text="External Interface:").grid(row=0, column=0, sticky=E)
        Button( frame, text='Add',
                command=lambda: self.extTableFrame.addRow() ).grid(row=0, column=1)
        self.extTableFrame = self.makeTable( frame, 'External Interfaces',
                                             [ 'Interface Name' ] )
        for externalInterface in self.prefValues.get('externalInterfaces', []):
            self.extTableFrame.addRow(value=[externalInterface])

    def externalInterfaces( self ):
        return [ row[ 0 ] for row in self.tableRows( self.extTableFrame ) if row[ 0 ] ]


class RouterDialog(LegacyNodeDialog):
    "Properties for a legacy (IP) router"

    def body(self, master):
        self.rootFrame = master
        n = Notebook(self.rootFrame)
        self.propFrame = Frame(n)
        self.ifaceFrame = Frame(n)
        self.routeFrame = Frame(n)
        self.extFrame = Frame(n)
        n.add(self.propFrame, text='Properties')
        n.add(self.ifaceFrame, text='Interfaces')
        n.add(self.routeFrame, text='Static Routes')
        n.add(self.extFrame, text='External Interfaces')
        n.pack()

        ### TAB 1: general
        Label(self.propFrame, text="Hostname:").grid(row=0, sticky=E)
        self.hostnameEntry = Entry(self.propFrame)
        self.hostnameEntry.grid(row=0, column=1, sticky='we')
        self.hostnameEntry.insert(0, self.prefValues.get('hostname', ''))

        Label(self.propFrame, text="IP Forwarding:").grid(row=1, sticky=E)
        self.fwd = IntVar()
        self.fwdButton = Checkbutton(self.propFrame, variable=self.fwd)
        self.fwdButton.grid(row=1, column=1, sticky=W)
        if self.prefValues.get('ipForward', '1') == '0':
            self.fwdButton.deselect()
        else:
            self.fwdButton.select()

        self.commandFields( self.propFrame, 2 )

        ### TAB 2: one IP per link
        if self.neighbors:
            text = ("One interface per link. Enter an address with prefix "
                    "length, e.g. 10.0.1.1/24. Leave blank to skip.")
        else:
            text = ("No links yet. Connect this router to other nodes, "
                    "then reopen this dialog to address its interfaces.")
        self.hint( self.ifaceFrame, text ).grid( row=0, column=0, sticky=W )
        self.ifaceTableFrame = self.makeTable( self.ifaceFrame, 'Interfaces',
                                               [ 'Connected To', 'IP Address' ] )
        saved = dict( ( entry[ 0 ], entry[ 1 ] )
                      for entry in self.prefValues.get('interfaces', []) )
        for neighbor in self.neighbors:
            self.ifaceTableFrame.addRow( value=[ neighbor, saved.get( neighbor, '' ) ],
                                         readonlyColumns=( 0, ) )

        ### TAB 3: static routes
        self.hint( self.routeFrame,
                   "Destination as a.b.c.d/n or 'default'. The next hop must be "
                   "on a directly connected network." ).grid( row=0, column=0, sticky=W )
        Button( self.routeFrame, text='Add',
                command=lambda: self.routeTableFrame.addRow() ).grid(row=0, column=1)
        self.routeTableFrame = self.makeTable( self.routeFrame, 'Static Routes',
                                               [ 'Destination Network', 'Next Hop' ] )
        for route in self.prefValues.get('routes', []):
            self.routeTableFrame.addRow( value=route )

        ### TAB 4: external interfaces
        self.externalTab( self.extFrame )

    def validate(self):
        for neighbor, ip in self.tableRows( self.ifaceTableFrame ):
            if ip and not validIPv4( ip, prefix=True ):
                return ("Interface to %s: '%s' is not a valid address with "
                        "prefix length (e.g. 10.0.1.1/24)." % ( neighbor, ip ))
        for network, hop in self.tableRows( self.routeTableFrame ):
            if not network and not hop:
                continue
            if not ( network == 'default' or validIPv4( network ) ):
                return ("Route destination '%s' must be a.b.c.d/n or 'default'."
                        % network)
            if not validIPv4( hop, prefix=False ):
                return "Route to '%s': '%s' is not a valid next-hop address." % (
                    network, hop )
        return None

    def apply(self):
        self.result = {
            'hostname': self.hostnameEntry.get().strip(),
            'ipForward': str(self.fwd.get()),
            'startCommand': self.startEntry.get(),
            'stopCommand': self.stopEntry.get(),
            'interfaces': [ [ n, ip ] for n, ip in
                            self.tableRows( self.ifaceTableFrame ) if ip ],
            'routes': [ [ net, hop ] for net, hop in
                        self.tableRows( self.routeTableFrame ) if net and hop ],
            'externalInterfaces': self.externalInterfaces() }


class LegacySwitchDialog(LegacyNodeDialog):
    "Properties for a legacy (L2) switch"

    def body(self, master):
        self.rootFrame = master
        n = Notebook(self.rootFrame)
        self.propFrame = Frame(n)
        self.portFrame = Frame(n)
        self.extFrame = Frame(n)
        n.add(self.propFrame, text='Properties')
        n.add(self.portFrame, text='Port VLANs')
        n.add(self.extFrame, text='External Interfaces')
        n.pack()

        ### TAB 1: general
        Label(self.propFrame, text="Hostname:").grid(row=0, sticky=E)
        self.hostnameEntry = Entry(self.propFrame)
        self.hostnameEntry.grid(row=0, column=1, sticky='we')
        self.hostnameEntry.insert(0, self.prefValues.get('hostname', ''))

        Label(self.propFrame, text="DPID:").grid(row=1, sticky=E)
        self.dpidEntry = Entry(self.propFrame)
        self.dpidEntry.grid(row=1, column=1, sticky='we')
        self.dpidEntry.insert(0, self.prefValues.get('dpid', ''))

        Label(self.propFrame, text="Management IP:").grid(row=2, sticky=E)
        self.ipEntry = Entry(self.propFrame)
        self.ipEntry.grid(row=2, column=1, sticky='we')
        self.ipEntry.insert(0, self.prefValues.get('switchIP', ''))

        Label(self.propFrame, text="Spanning Tree (STP):").grid(row=3, sticky=E)
        self.stp = IntVar()
        self.stpButton = Checkbutton(self.propFrame, variable=self.stp)
        self.stpButton.grid(row=3, column=1, sticky=W)
        if self.prefValues.get('stp', '0') == '1':
            self.stpButton.select()
        else:
            self.stpButton.deselect()

        Label(self.propFrame, text="MAC Aging (sec):").grid(row=4, sticky=E)
        self.agingEntry = Entry(self.propFrame)
        self.agingEntry.grid(row=4, column=1, sticky='we')
        self.agingEntry.insert(0, self.prefValues.get('macAging', ''))

        self.commandFields( self.propFrame, 5 )

        ### TAB 2: VLAN per port
        self.hint( self.portFrame,
                   "One port per link. Blank = untagged. A single ID (10) makes "
                   "an access port; a comma list (10,20,30) makes a trunk." ).grid(
                       row=0, column=0, sticky=W )
        self.portTableFrame = self.makeTable( self.portFrame, 'Ports',
                                              [ 'Connected To', 'VLAN ID(s)' ] )
        saved = dict( ( entry[ 0 ], entry[ 1 ] )
                      for entry in self.prefValues.get('ports', []) )
        for neighbor in self.neighbors:
            self.portTableFrame.addRow( value=[ neighbor, saved.get( neighbor, '' ) ],
                                        readonlyColumns=( 0, ) )

        ### TAB 3: external interfaces
        self.externalTab( self.extFrame )

    @staticmethod
    def vlanList( text ):
        return [ v.strip() for v in text.split( ',' ) if v.strip() ]

    def validate(self):
        hostname = self.hostnameEntry.get().strip()
        dpid = self.dpidEntry.get().strip()
        if dpid and not re.match( r'^[0-9a-fA-F]{1,16}$', dpid ):
            return "DPID must be 1-16 hexadecimal digits."
        if not dpid and not re.findall( r'\d+', hostname ):
            return ("Unable to derive a datapath ID from '%s'. Specify a DPID "
                    "or use a name such as s23." % hostname)
        ip = self.ipEntry.get().strip()
        if ip and not validIPv4( ip ):
            return "Management IP '%s' is not a valid IPv4 address." % ip
        aging = self.agingEntry.get().strip()
        if aging and not ( aging.isdigit() and 10 <= int( aging ) <= 1000000 ):
            return "MAC aging time must be between 10 and 1000000 seconds."
        for neighbor, vlans in self.tableRows( self.portTableFrame ):
            for vlan in self.vlanList( vlans ):
                if not ( vlan.isdigit() and 1 <= int( vlan ) <= 4094 ):
                    return "Port to %s: '%s' is not a VLAN ID (1-4094)." % (
                        neighbor, vlan )
        return None

    def apply(self):
        self.result = {
            'hostname': self.hostnameEntry.get().strip(),
            'dpid': self.dpidEntry.get().strip(),
            'switchIP': self.ipEntry.get().strip(),
            'stp': str(self.stp.get()),
            'macAging': self.agingEntry.get().strip(),
            'startCommand': self.startEntry.get(),
            'stopCommand': self.stopEntry.get(),
            'ports': [ [ n, ','.join( self.vlanList( v ) ) ] for n, v in
                       self.tableRows( self.portTableFrame ) if self.vlanList( v ) ],
            'externalInterfaces': self.externalInterfaces() }


class VerticalScrolledTable(LabelFrame):
    """A pure Tkinter scrollable frame that actually works!

    * Use the 'interior' attribute to place widgets inside the scrollable frame
    * Construct and pack/place/grid normally
    * This frame only allows vertical scrolling

    """
    def __init__(self, parent, rows=2, columns=2, title=None, **kw):
        LabelFrame.__init__(self, parent, text=title, padx=5, pady=5, **kw)

        # create a canvas object and a vertical scrollbar for scrolling it
        vscrollbar = Scrollbar(self, orient=VERTICAL)
        vscrollbar.pack(fill=Y, side=RIGHT, expand=FALSE)
        canvas = Canvas(self, bd=0, highlightthickness=0,
                        yscrollcommand=vscrollbar.set)
        canvas.pack(side=LEFT, fill=BOTH, expand=TRUE)
        vscrollbar.config(command=canvas.yview)

        # reset the view
        canvas.xview_moveto(0)
        canvas.yview_moveto(0)

        # create a frame inside the canvas which will be scrolled with it
        self.interior = interior = TableFrame(canvas, rows=rows, columns=columns)
        interior_id = canvas.create_window(0, 0, window=interior,
                                           anchor=NW)

        # track changes to the canvas and frame width and sync them,
        # also updating the scrollbar
        def _configure_interior(_event):
        # update the scrollbars to match the size of the inner frame
            size = (interior.winfo_reqwidth(), interior.winfo_reqheight())
            canvas.config(scrollregion="0 0 %s %s" % size)
            if interior.winfo_reqwidth() != canvas.winfo_width():
            # update the canvas's width to fit the inner frame
                canvas.config(width=interior.winfo_reqwidth())
        interior.bind('<Configure>', _configure_interior)

        def _configure_canvas(_event):
            if interior.winfo_reqwidth() != canvas.winfo_width():
                # update the inner frame's width to fill the canvas
                canvas.itemconfigure(interior_id, width=canvas.winfo_width())
        canvas.bind('<Configure>', _configure_canvas)

class TableFrame(Frame):
    def __init__(self, parent, rows=2, columns=2):

        Frame.__init__(self, parent, background="black")
        self._widgets = []
        self.rows = rows
        self.columns = columns
        for row in range(rows):
            current_row = []
            for column in range(columns):
                label = Entry(self, borderwidth=0)
                label.grid(row=row, column=column, sticky="wens", padx=1, pady=1)
                current_row.append(label)
            self._widgets.append(current_row)

    def set(self, row, column, value):
        widget = self._widgets[row][column]
        widget.insert(0, value)

    def get(self, row, column):
        widget = self._widgets[row][column]
        return widget.get()

    def addRow( self, value=None, readonly=False, readonlyColumns=() ):
        # debug( "Adding row " + str(self.rows +1), '\n' )
        current_row = []
        for column in range(self.columns):
            label = Entry(self, borderwidth=0)
            label.grid(row=self.rows, column=column, sticky="wens", padx=1, pady=1)
            if value is not None:
                label.insert(0, value[column])
            if readonly or column in readonlyColumns:
                label.configure(state='readonly')
            current_row.append(label)
        self._widgets.append(current_row)
        self.update_idletasks()
        self.rows += 1

class LinkDialog(tkSimpleDialog.Dialog):

    def __init__(self, parent, title, linkDefaults):

        self.linkValues = linkDefaults

        tkSimpleDialog.Dialog.__init__(self, parent, title)

    def body(self, master):

        self.var = StringVar(master)
        Label(master, text="Bandwidth:").grid(row=0, sticky=E)
        self.e1 = Entry(master)
        self.e1.grid(row=0, column=1)
        Label(master, text="Mbit").grid(row=0, column=2, sticky=W)
        if 'bw' in self.linkValues:
            self.e1.insert(0,str(self.linkValues['bw']))

        Label(master, text="Delay:").grid(row=1, sticky=E)
        self.e2 = Entry(master)
        self.e2.grid(row=1, column=1)
        if 'delay' in self.linkValues:
            self.e2.insert(0, self.linkValues['delay'])

        Label(master, text="Loss:").grid(row=2, sticky=E)
        self.e3 = Entry(master)
        self.e3.grid(row=2, column=1)
        Label(master, text="%").grid(row=2, column=2, sticky=W)
        if 'loss' in self.linkValues:
            self.e3.insert(0, str(self.linkValues['loss']))

        Label(master, text="Max Queue size:").grid(row=3, sticky=E)
        self.e4 = Entry(master)
        self.e4.grid(row=3, column=1)
        if 'max_queue_size' in self.linkValues:
            self.e4.insert(0, str(self.linkValues['max_queue_size']))

        Label(master, text="Jitter:").grid(row=4, sticky=E)
        self.e5 = Entry(master)
        self.e5.grid(row=4, column=1)
        if 'jitter' in self.linkValues:
            self.e5.insert(0, self.linkValues['jitter'])

        Label(master, text="Speedup:").grid(row=5, sticky=E)
        self.e6 = Entry(master)
        self.e6.grid(row=5, column=1)
        if 'speedup' in self.linkValues:
            self.e6.insert(0, str(self.linkValues['speedup']))

        return self.e1 # initial focus

    def apply(self):
        self.result = {}
        if len(self.e1.get()) > 0:
            self.result['bw'] = int(self.e1.get())
        if len(self.e2.get()) > 0:
            self.result['delay'] = self.e2.get()
        if len(self.e3.get()) > 0:
            self.result['loss'] = int(self.e3.get())
        if len(self.e4.get()) > 0:
            self.result['max_queue_size'] = int(self.e4.get())
        if len(self.e5.get()) > 0:
            self.result['jitter'] = self.e5.get()
        if len(self.e6.get()) > 0:
            self.result['speedup'] = int(self.e6.get())

class ControllerDialog(tkSimpleDialog.Dialog):

    def __init__(self, parent, title, ctrlrDefaults=None):

        if ctrlrDefaults:
            self.ctrlrValues = ctrlrDefaults

        tkSimpleDialog.Dialog.__init__(self, parent, title)

    def body(self, master):

        self.var = StringVar(master)
        self.protcolvar = StringVar(master)

        rowCount=0
        # Field for Hostname
        Label(master, text="Name:").grid(row=rowCount, sticky=E)
        self.hostnameEntry = Entry(master)
        self.hostnameEntry.grid(row=rowCount, column=1)
        self.hostnameEntry.insert(0, self.ctrlrValues['hostname'])
        rowCount+=1

        # Field for Remove Controller Port
        Label(master, text="Controller Port:").grid(row=rowCount, sticky=E)
        self.e2 = Entry(master)
        self.e2.grid(row=rowCount, column=1)
        self.e2.insert(0, self.ctrlrValues['remotePort'])
        rowCount+=1

        # Field for Controller Type
        Label(master, text="Controller Type:").grid(row=rowCount, sticky=E)
        controllerType = self.ctrlrValues['controllerType']
        self.o1 = OptionMenu(master, self.var, "Remote Controller", "In-Band Controller", "OpenFlow Reference", "OVS Controller")
        self.o1.grid(row=rowCount, column=1, sticky=W)
        if controllerType == 'ref':
            self.var.set("OpenFlow Reference")
        elif controllerType == 'inband':
            self.var.set("In-Band Controller")
        elif controllerType == 'remote':
            self.var.set("Remote Controller")
        else:
            self.var.set("OVS Controller")
        rowCount+=1

        # Field for Controller Protcol
        Label(master, text="Protocol:").grid(row=rowCount, sticky=E)
        if 'controllerProtocol' in self.ctrlrValues:
            controllerProtocol = self.ctrlrValues['controllerProtocol']
        else:
            controllerProtocol = 'tcp'
        self.protcol = OptionMenu(master, self.protcolvar, "TCP", "SSL")
        self.protcol.grid(row=rowCount, column=1, sticky=W)
        if controllerProtocol == 'ssl':
            self.protcolvar.set("SSL")
        else:
            self.protcolvar.set("TCP")
        rowCount+=1

        # Field for Remove Controller IP
        remoteFrame= LabelFrame(master, text='Remote/In-Band Controller', padx=5, pady=5)
        remoteFrame.grid(row=rowCount, column=0, columnspan=2, sticky=W)

        Label(remoteFrame, text="IP Address:").grid(row=0, sticky=E)
        self.e1 = Entry(remoteFrame)
        self.e1.grid(row=0, column=1)
        self.e1.insert(0, self.ctrlrValues['remoteIP'])
        rowCount+=1

        return self.hostnameEntry # initial focus

    def apply(self):
        self.result = { 'hostname': self.hostnameEntry.get(),
                        'remoteIP': self.e1.get(),
                        'remotePort': int(self.e2.get())}

        controllerType = self.var.get()
        if controllerType == 'Remote Controller':
            self.result['controllerType'] = 'remote'
        elif controllerType == 'In-Band Controller':
            self.result['controllerType'] = 'inband'
        elif controllerType == 'OpenFlow Reference':
            self.result['controllerType'] = 'ref'
        else:
            self.result['controllerType'] = 'ovsc'
        controllerProtocol = self.protcolvar.get()
        if controllerProtocol == 'SSL':
            self.result['controllerProtocol'] = 'ssl'
        else:
            self.result['controllerProtocol'] = 'tcp'

class DropEvent( object ):
    "Minimal stand-in for a canvas click event (x, y in canvas widget coords)."
    def __init__( self, x, y ):
        self.x, self.y = x, y


class ToolTip(object):

    delay = 450  # ms before the tip appears

    def __init__(self, widget):
        self.widget = widget
        self.tipwindow = None
        self.id = None
        self.x = self.y = 0
        self.text = ''

    def showtip(self, text):
        "Schedule display of text in a tooltip window"
        self.text = text
        self.cancel()
        if self.tipwindow or not self.text:
            return
        self.id = self.widget.after(self.delay, self._show)

    def cancel(self):
        if self.id is not None:
            try:
                self.widget.after_cancel(self.id)
            except TclError:
                pass
            self.id = None

    def _show(self):
        "Actually display the tooltip, to the right of the widget"
        self.id = None
        if self.tipwindow or not self.text:
            return
        try:
            x = self.widget.winfo_rootx() + self.widget.winfo_width() + 8
            y = self.widget.winfo_rooty() + self.widget.winfo_height() // 2 - 12
        except TclError:
            return
        self.tipwindow = tw = Toplevel(self.widget, bg=Theme.header)
        tw.wm_overrideredirect(1)
        tw.wm_geometry("+%d+%d" % (x, y))
        try:
            # For Mac OS
            # pylint: disable=protected-access
            tw.tk.call("::tk::unsupported::MacWindowStyle",
                       "style", tw._w,
                       "help", "noActivates")
            # pylint: enable=protected-access
        except TclError:
            pass
        label = Label(tw, text=self.text, justify=LEFT,
                      background=Theme.header, foreground=Theme.headerText,
                      relief='flat', borderwidth=0, padx=10, pady=5,
                      font=Theme.font(-1))
        label.pack()

    def hidetip(self):
        self.cancel()
        tw = self.tipwindow
        self.tipwindow = None
        if tw:
            tw.destroy()

class MiniEdit( Frame ):

    "A simple network editor for Mininet."

    # Interaction state (drag and drop, hover)
    toolDragTool = None
    toolDragging = False
    toolDragMoved = False
    toolDragOrigin = ( 0, 0 )
    toolGhost = None
    hoverItem = None
    hoverBlocked = False
    dragItem = None
    dragOffset = ( 0, 0 )
    linking = False
    snapOn = False
    gridStep = 24
    group = frozenset()
    groupStart = {}
    bandStart = None
    bandBase = frozenset()
    placementTools = ( 'Host', 'Switch', 'LegacySwitch', 'LegacyRouter',
                       'Controller' )

    def __init__( self, parent=None, cheight=600, cwidth=1000 ):

        self.defaultIpBase='10.0.0.0/8'

        self.nflowDefaults = {'nflowTarget':'',
                              'nflowTimeout':'600',
                              'nflowAddId':'0'}
        self.sflowDefaults = {'sflowTarget':'',
                              'sflowSampling':'400',
                              'sflowHeader':'128',
                              'sflowPolling':'30'}

        self.appPrefs={
            "ipBase": self.defaultIpBase,
            "startCLI": "0",
            "terminalType": 'xterm',
            "switchType": 'ovs',
            "dpctl": '',
            'sflow':self.sflowDefaults,
            'netflow':self.nflowDefaults,
            'openFlowVersions':{'ovsOf10':'1',
                                'ovsOf11':'0',
                                'ovsOf12':'0',
                                'ovsOf13':'0'}

        }


        Frame.__init__( self, parent )
        self.action = None
        self.appName = 'MiniEdit'

        # Title
        self.top = self.winfo_toplevel()
        self.top.title( self.appName )

        # Style
        Theme.apply( self.top )
        self.fixedFont = tkFont.Font( family=Theme.mono, size=Theme.size + 2 )
        self.font = Theme.font()
        self.smallFont = Theme.font( -1 )
        self.bg = Theme.canvasBg
        self.configure( bg=Theme.appBg )
        self.top.configure( bg=Theme.appBg )

        # Window geometry: start large, but allow shrinking
        sw, sh = self.top.winfo_screenwidth(), self.top.winfo_screenheight()
        ww, wh = min( 1280, int( sw * .85 ) ), min( 820, int( sh * .85 ) )
        self.top.geometry( '%dx%d+%d+%d' % ( ww, wh, ( sw - ww ) // 2,
                                             max( 0, ( sh - wh ) // 3 ) ) )
        self.top.minsize( 720, 460 )

        # Menu bar
        self.createMenubar()

        # Header bar (title, file actions, run controls)
        self.header = self.createHeader()

        # Editing canvas
        self.cheight, self.cwidth = cheight, cwidth
        self.gridSize = None
        self.cframe, self.canvas = self.createCanvas()

        # Toolbar
        self.controllers = {}

        # Toolbar
        self.images = miniEditImages()
        self.buttons = {}
        self.active = None
        self.tools = ( 'Select', 'Host', 'Switch', 'LegacySwitch', 'LegacyRouter', 'NetLink', 'Controller' )
        self.toolLabels = { 'Select': 'Select', 'Host': 'Host',
                            'Switch': 'Switch', 'LegacySwitch': 'L2 Switch',
                            'LegacyRouter': 'Router', 'NetLink': 'Link',
                            'Controller': 'Controller' }
        self.toolTips = { 'Select': 'Select & move nodes',
                          'Host': 'Add a host',
                          'Switch': 'Add an OpenFlow switch',
                          'LegacySwitch': 'Add a legacy (L2) switch',
                          'LegacyRouter': 'Add a legacy router',
                          'NetLink': 'Draw links: drag from node to node',
                          'Controller': 'Add an OpenFlow controller' }
        self.toolHints = {
            'Select': 'Drag to move · box-select on empty space · '
                      'Ctrl+click adds · Shift+drag links · Del removes',
            'Host': 'Click on the canvas to place a host (or drag one in '
                    'from the toolbar)',
            'Switch': 'Click on the canvas to place an OpenFlow switch '
                      '(or drag one in)',
            'LegacySwitch': 'Click on the canvas to place a legacy switch '
                            '(or drag one in)',
            'LegacyRouter': 'Click on the canvas to place a legacy router '
                            '(or drag one in)',
            'NetLink': 'Press on a node and drag to another node to connect them',
            'Controller': 'Click on the canvas to place a controller '
                          '(or drag one in)' }
        self.customColors = { 'Switch': 'darkGreen', 'Host': 'blue' }

        # Initialize node data (needed before the toolbar activates a tool)
        self.nodeBindings = self.createNodeBindings()
        self.nodePrefixes = { 'LegacyRouter': 'r', 'LegacySwitch': 's', 'Switch': 's', 'Host': 'h' , 'Controller': 'c'}
        self.widgetToItem = {}
        self.itemToWidget = {}

        self.statusbar = self.createStatusbar()
        self.toolbar = self.createToolbar()

        # Layout
        self.header.grid( column=0, row=0, columnspan=2, sticky='ew' )
        self.toolbar.grid( column=0, row=1, sticky='nsew')
        self.cframe.grid( column=1, row=1, sticky='nsew' )
        self.statusbar.grid( column=0, row=2, columnspan=2, sticky='ew' )
        self.columnconfigure( 1, weight=1 )
        self.rowconfigure( 1, weight=1 )
        self.pack( expand=True, fill='both' )

        # About box
        self.aboutBox = None

        # Initialize link tool
        self.link = self.linkWidget = None

        # Selection support
        self.selection = None
        self.shownSelection = None

        # Keyboard bindings (on the toplevel, so they work wherever focus is)
        keys = {
            '<Control-q>': lambda e: self.quit(),
            '<Control-n>': lambda e: self.newTopology(),
            '<Control-o>': lambda e: self.loadTopology(),
            '<Control-s>': lambda e: self.saveTopology(),
            '<Control-S>': lambda e: self.saveTopology( saveAs=True ),
            '<Control-e>': lambda e: self.exportScript(),
            '<Control-comma>': lambda e: self.prefDetails(),
            '<Control-a>': lambda e: self.selectAll(),
            '<KeyPress-g>': lambda e: self.toggleSnap(),
            '<F5>': lambda e: self.doRun(),
            '<Shift-F5>': lambda e: self.doStop(),
            '<Escape>': lambda e: self.escape(),
            '<KeyPress-Delete>': self.deleteSelection,
            '<KeyPress-BackSpace>': self.deleteSelection,
        }
        for i, tool in enumerate( self.tools ):
            keys[ '<KeyPress-%d>' % ( i + 1 ) ] = (
                lambda e, t=tool: self.activate( t ) )
        for seq, func in keys.items():
            self.top.bind( seq, func )
        self.top.bind( '<Configure>', self.onResize, add='+' )
        self.focus()

        self.hostPopup = Menu(self.top, tearoff=0)
        self.hostPopup.add_command(label='Host Options', font=self.font)
        self.hostPopup.add_separator()
        self.hostPopup.add_command(label='Properties', font=self.font, command=self.hostDetails )

        self.hostRunPopup = Menu(self.top, tearoff=0)
        self.hostRunPopup.add_command(label='Host Options', font=self.font)
        self.hostRunPopup.add_separator()
        self.hostRunPopup.add_command(label='Terminal', font=self.font, command=self.xterm )

        self.legacyRouterRunPopup = Menu(self.top, tearoff=0)
        self.legacyRouterRunPopup.add_command(label='Router Options', font=self.font)
        self.legacyRouterRunPopup.add_separator()
        self.legacyRouterRunPopup.add_command(label='Terminal', font=self.font, command=self.xterm )

        self.legacyRouterPopup = Menu(self.top, tearoff=0)
        self.legacyRouterPopup.add_command(label='Router Options', font=self.font)
        self.legacyRouterPopup.add_separator()
        self.legacyRouterPopup.add_command(label='Properties', font=self.font, command=self.legacyRouterDetails )

        self.legacySwitchPopup = Menu(self.top, tearoff=0)
        self.legacySwitchPopup.add_command(label='L2 Switch Options', font=self.font)
        self.legacySwitchPopup.add_separator()
        self.legacySwitchPopup.add_command(label='Properties', font=self.font, command=self.legacySwitchDetails )

        self.switchPopup = Menu(self.top, tearoff=0)
        self.switchPopup.add_command(label='Switch Options', font=self.font)
        self.switchPopup.add_separator()
        self.switchPopup.add_command(label='Properties', font=self.font, command=self.switchDetails )

        self.switchRunPopup = Menu(self.top, tearoff=0)
        self.switchRunPopup.add_command(label='Switch Options', font=self.font)
        self.switchRunPopup.add_separator()
        self.switchRunPopup.add_command(label='List bridge details', font=self.font, command=self.listBridge )

        self.linkPopup = Menu(self.top, tearoff=0)
        self.linkPopup.add_command(label='Link Options', font=self.font)
        self.linkPopup.add_separator()
        self.linkPopup.add_command(label='Properties', font=self.font, command=self.linkDetails )

        self.linkRunPopup = Menu(self.top, tearoff=0)
        self.linkRunPopup.add_command(label='Link Options', font=self.font)
        self.linkRunPopup.add_separator()
        self.linkRunPopup.add_command(label='Link Up', font=self.font, command=self.linkUp )
        self.linkRunPopup.add_command(label='Link Down', font=self.font, command=self.linkDown )

        self.controllerPopup = Menu(self.top, tearoff=0)
        self.controllerPopup.add_command(label='Controller Options', font=self.font)
        self.controllerPopup.add_separator()
        self.controllerPopup.add_command(label='Properties', font=self.font, command=self.controllerDetails )


        # Event handling initalization
        self.linkx = self.linky = self.linkItem = None
        self.lastSelection = None

        # Model initialization
        self.links = {}
        self.downLinks = set()
        self.hostOpts = {}
        self.switchOpts = {}
        self.hostCount = 0
        self.switchCount = 0
        self.controllerCount = 0
        self.net = None

        # Close window gracefully
        Wm.wm_protocol( self.top, name='WM_DELETE_WINDOW', func=self.quit )

        # Keep status bar, hint and scroll region fresh
        self.lastContentBBox = None
        self.updateRunState()
        self.after( 100, self.tick )

    def quit( self ):
        "Stop our network, if any, then quit."
        self.stop()
        Frame.quit( self )

    def createMenubar( self ):
        "Create our menu bar."

        font = self.font

        mbar = Menu( self.top, font=font, bg=Theme.surface, bd=0,
                     activebackground=Theme.hoverSoft,
                     activeforeground=Theme.text )
        self.top.configure( menu=mbar )


        fileMenu = Menu( mbar, tearoff=False )
        mbar.add_cascade( label="File", font=font, menu=fileMenu )
        fileMenu.add_command( label="New", font=font, command=self.newTopology,
                              accelerator='Ctrl+N' )
        fileMenu.add_command( label="Open...", font=font, command=self.loadTopology,
                              accelerator='Ctrl+O' )
        fileMenu.add_command( label="Save", font=font, command=self.saveTopology,
                              accelerator='Ctrl+S' )
        fileMenu.add_command( label="Save As...", font=font,
                              command=lambda: self.saveTopology( saveAs=True ),
                              accelerator='Ctrl+Shift+S' )
        fileMenu.add_command( label="Export Level 2 Script...", font=font,
                              command=self.exportScript, accelerator='Ctrl+E' )
        fileMenu.add_separator()
        fileMenu.add_command( label='Quit', command=self.quit, font=font,
                              accelerator='Ctrl+Q' )

        editMenu = Menu( mbar, tearoff=False )
        mbar.add_cascade( label="Edit", font=font, menu=editMenu )
        editMenu.add_command( label="Delete Selection", font=font,
                              command=lambda: self.deleteSelection( None ),
                              accelerator='Del' )
        editMenu.add_separator()
        editMenu.add_command( label="Preferences...", font=font,
                              command=self.prefDetails, accelerator='Ctrl+,' )

        toolMenu = Menu( mbar, tearoff=False )
        mbar.add_cascade( label="Tools", font=font, menu=toolMenu )
        for i, tool in enumerate( self.toolNames() ):
            toolMenu.add_command( label=self.toolLabelFor( tool ), font=font,
                                  command=partial( self.activate, tool ),
                                  accelerator=str( i + 1 ) )

        runMenu = Menu( mbar, tearoff=False )
        mbar.add_cascade( label="Run", font=font, menu=runMenu )
        runMenu.add_command( label="Run", font=font, command=self.doRun,
                             accelerator='F5' )
        runMenu.add_command( label="Stop", font=font, command=self.doStop,
                             accelerator='Shift+F5' )
        runMenu.add_separator()
        runMenu.add_command( label='Show OVS Summary', font=font, command=self.ovsShow )
        runMenu.add_command( label='Root Terminal', font=font, command=self.rootTerminal )

        # Application menu
        appMenu = Menu( mbar, tearoff=False )
        mbar.add_cascade( label="Help", font=font, menu=appMenu )
        appMenu.add_command( label='About MiniEdit', command=self.about,
                             font=font)

    @staticmethod
    def toolNames():
        "Tool order (also used before self.tools exists)."
        return ( 'Select', 'Host', 'Switch', 'LegacySwitch', 'LegacyRouter',
                 'NetLink', 'Controller' )

    def toolLabelFor( self, tool ):
        labels = getattr( self, 'toolLabels', None ) or {
            'LegacySwitch': 'L2 Switch', 'LegacyRouter': 'Router',
            'NetLink': 'Link' }
        return labels.get( tool, tool )

    # Header and status bar

    def createHeader( self ):
        "Create the dark top bar with file actions and run controls."
        h = Frame( self, bg=Theme.header, padx=14, pady=8,
                   highlightthickness=1, highlightbackground=Theme.border )

        # Run controls on the right (packed first so they never get clipped)
        self.stopButton = modernButton( h, u'■  Stop', self.doStop,
                                        kind='danger', padx=14, pady=4 )
        self.stopButton.pack( side=RIGHT )
        self.createToolTip( self.stopButton, 'Stop the network  (Shift+F5)' )
        self.runButton = modernButton( h, u'▶  Run', self.doRun,
                                       kind='success', padx=14, pady=4 )
        self.runButton.pack( side=RIGHT, padx=( 0, 8 ) )
        self.createToolTip( self.runButton, 'Build and start the network  (F5)' )
        self.statePill = Label( h, text='', bg=Theme.headerHover,
                                fg=Theme.headerMuted, padx=10, pady=3,
                                font=Theme.font( -1, 'bold' ) )
        self.statePill.pack( side=RIGHT, padx=( 0, 12 ) )

        logo = Canvas( h, width=22, height=22, bg=Theme.header,
                       highlightthickness=0, bd=0 )
        # Tiny three-node "network" mark
        logo.create_line( 5, 16, 11, 5, 17, 16, 5, 16, fill='#60A5FA', width=2 )
        for x, y in ( ( 5, 16 ), ( 11, 5 ), ( 17, 16 ) ):
            logo.create_oval( x - 3, y - 3, x + 3, y + 3, fill='#60A5FA',
                              outline='' )
        logo.pack( side=LEFT, padx=( 0, 8 ) )
        Label( h, text=self.appName, bg=Theme.header, fg=Theme.headerText,
               font=Theme.font( 3, 'bold' ) ).pack( side=LEFT )

        # Items that are hidden progressively as the window narrows:
        # list of ( widget, pack options, minimum window width )
        self.headerResponsive = []
        subtitle = Label( h, text='Mininet network editor', bg=Theme.header,
                          fg=Theme.headerMuted, font=Theme.font( -1 ) )
        self.headerResponsive.append(
            ( subtitle, dict( side=LEFT, padx=( 8, 0 ), pady=( 3, 0 ) ), 1040 ) )
        sep = Frame( h, width=1, bg=Theme.border )
        self.headerResponsive.append(
            ( sep, dict( side=LEFT, fill='y', padx=14, pady=2 ), 0 ) )

        for text, cmd, tip, minWidth in (
                ( 'New', self.newTopology, 'New topology  (Ctrl+N)', 0 ),
                ( 'Open', self.loadTopology, 'Open a .mn topology  (Ctrl+O)', 0 ),
                ( 'Save', self.saveTopology, 'Save topology  (Ctrl+S)', 0 ),
                ( 'Export', self.exportScript,
                  'Export a Mininet Python script  (Ctrl+E)', 780 ),
                ( 'Preferences', self.prefDetails,
                  'Network preferences  (Ctrl+,)', 880 ) ):
            b = modernButton( h, text, cmd, kind='ghost', padx=10, pady=4 )
            self.createToolTip( b, tip )
            self.headerResponsive.append(
                ( b, dict( side=LEFT, padx=1 ), minWidth ) )
        self.headerMode = None
        self.layoutHeader( 10000 )
        return h

    def layoutHeader( self, width ):
        "Show/hide header items to fit the window width."
        mode = tuple( width >= minWidth
                      for _w, _o, minWidth in self.headerResponsive )
        if mode == self.headerMode:
            return
        self.headerMode = mode
        for widget, _opts, _m in self.headerResponsive:
            widget.pack_forget()
        for ( widget, opts, _m ), show in zip( self.headerResponsive, mode ):
            if show:
                widget.pack( **opts )

    def layoutToolbar( self, height ):
        "Use a compact, icon-only tool palette on short windows."
        compact = height < 660
        if compact == getattr( self, 'toolbarCompact', None ):
            return
        self.toolbarCompact = compact
        for tool, b in self.buttons.items():
            if tool in self.images:
                b.configure( compound='none' if compact else 'top',
                             pady=7 if compact else 6 )
        if compact:
            self.legend.pack_forget()
        else:
            self.legend.pack( fill='x' )

    def onResize( self, event ):
        "Adapt layout when the main window is resized."
        if event.widget is not self.top:
            return
        self.layoutHeader( event.width )
        self.layoutToolbar( event.height )

    def createStatusbar( self ):
        "Create the bottom status bar."
        outer = Frame( self, bg=Theme.border )
        s = Frame( outer, bg=Theme.surface, padx=12, pady=4 )
        s.pack( fill='both', expand=True, pady=( 1, 0 ) )
        def sep():
            Frame( s, width=1, bg=Theme.border ).pack( side=RIGHT, fill='y',
                                                       padx=10 )
        # Right-hand items first, so a long hint never pushes them out
        self.countLabel = Label( s, text='', bg=Theme.surface, fg=Theme.text,
                                 font=Theme.font( -1 ) )
        self.countLabel.pack( side=RIGHT )
        sep()
        self.toolLabel = Label( s, text='', bg=Theme.surface, fg=Theme.accent,
                                font=Theme.font( -1, 'bold' ) )
        self.toolLabel.pack( side=RIGHT )
        sep()
        self.snapLabel = Label( s, text='Snap: off', bg=Theme.surface,
                                fg=Theme.muted, font=Theme.font( -1, 'bold' ),
                                cursor='hand2' )
        self.snapLabel.bind( '<Button-1>', lambda _e: self.toggleSnap() )
        self.snapLabel.bind( '<Enter>', lambda _e: self.snapLabel.configure(
            fg=Theme.accent if self.snapOn else Theme.text ), add='+' )
        self.snapLabel.bind( '<Leave>', lambda _e: self.snapLabel.configure(
            fg=Theme.accent if self.snapOn else Theme.muted ), add='+' )
        self.snapLabel.pack( side=RIGHT )
        self.createToolTip( self.snapLabel, 'Snap devices to the grid  (G)' )
        sep()
        self.infoLabel = Label( s, text='', bg=Theme.surface, fg=Theme.text,
                                font=Theme.font( -1 ) )
        self.infoLabel.pack( side=RIGHT )
        self.hintLabel = Label( s, text='', bg=Theme.surface, fg=Theme.muted,
                                font=Theme.font( -1 ), anchor='w' )
        self.hintLabel.pack( side=LEFT, fill='x', expand=True )
        return outer

    # Canvas

    # Tags of real content (as opposed to grid lines and hints)
    contentTags = ( 'link', 'Host', 'Switch', 'LegacySwitch', 'LegacyRouter',
                    'Controller' )

    def createCanvas( self ):
        "Create and return our scrolling canvas frame."
        f = Frame( self, bg=Theme.canvasBg )

        canvas = Canvas( f, width=400, height=300, bg=self.bg,
                         highlightthickness=0, bd=0 )

        # Scroll bars
        xbar = ttk.Scrollbar( f, orient='horizontal', command=canvas.xview,
                              style='Modern.Horizontal.TScrollbar' )
        ybar = ttk.Scrollbar( f, orient='vertical', command=canvas.yview,
                              style='Modern.Vertical.TScrollbar' )
        def autoHide( bar, first, last ):
            "Only show a scrollbar when there is something to scroll."
            first, last = float( first ), float( last )
            if first <= 0.0 and last >= 1.0:
                bar.grid_remove()
            else:
                bar.grid()
            bar.set( first, last )
        canvas.configure( xscrollcommand=partial( autoHide, xbar ),
                          yscrollcommand=partial( autoHide, ybar ),
                          xscrollincrement=20, yscrollincrement=20 )

        # Resize box
        resize = Frame( f, bg=Theme.canvasBg )

        # Layout
        canvas.grid( row=0, column=0, sticky='nsew')
        ybar.grid( row=0, column=1, sticky='ns')
        xbar.grid( row=1, column=0, sticky='ew' )
        resize.grid( row=1, column=1, sticky='nsew' )

        # Resize behavior
        f.rowconfigure( 0, weight=1 )
        f.columnconfigure( 0, weight=1 )
        canvas.bind( '<Configure>', lambda event: self.updateScrollRegion() )

        # Mouse bindings
        canvas.bind( '<ButtonPress-1>', self.clickCanvas )
        canvas.bind( '<B1-Motion>', self.dragCanvas )
        canvas.bind( '<ButtonRelease-1>', self.releaseCanvas )

        # Scrolling and panning
        self.bindScrolling( canvas, canvas )
        canvas.bind( '<ButtonPress-2>', self.panStart )
        canvas.bind( '<B2-Motion>', self.panDrag )
        canvas.bind( '<ButtonRelease-2>', self.panEnd )

        return f, canvas

    def bindScrolling( self, widget, canvas ):
        "Mouse wheel (and shift+wheel) scrolling for widget."
        def wheel( event, horizontal=False ):
            if getattr( event, 'num', None ) == 4:
                delta = -1
            elif getattr( event, 'num', None ) == 5:
                delta = 1
            else:
                delta = -1 if event.delta > 0 else 1
            if horizontal:
                canvas.xview_scroll( delta * 2, 'units' )
            else:
                canvas.yview_scroll( delta * 2, 'units' )
            return 'break'
        widget.bind( '<MouseWheel>', wheel )
        widget.bind( '<Shift-MouseWheel>', lambda e: wheel( e, True ) )
        widget.bind( '<Button-4>', wheel )
        widget.bind( '<Button-5>', wheel )
        widget.bind( '<Shift-Button-4>', lambda e: wheel( e, True ) )
        widget.bind( '<Shift-Button-5>', lambda e: wheel( e, True ) )

    def panStart( self, event ):
        "Begin panning the canvas."
        self.canvas.scan_mark( event.x, event.y )
        self.canvas.configure( cursor='fleur' )

    def panDrag( self, event ):
        "Pan the canvas."
        self.canvas.scan_dragto( event.x, event.y, gain=1 )

    def panEnd( self, _event=None ):
        "Finish panning."
        self.activateCursor()

    def drawGrid( self, width, height ):
        "Draw a subtle background grid covering width x height."
        size = ( int( width ), int( height ) )
        if self.gridSize == size:
            return
        self.gridSize = size
        c = self.canvas
        c.delete( 'grid' )
        step = 24
        for x in range( 0, size[ 0 ] + step, step ):
            color = Theme.gridMajor if x % ( step * 5 ) == 0 else Theme.gridMinor
            c.create_line( x, 0, x, size[ 1 ], fill=color, tags='grid',
                           state='disabled' )
        for y in range( 0, size[ 1 ] + step, step ):
            color = Theme.gridMajor if y % ( step * 5 ) == 0 else Theme.gridMinor
            c.create_line( 0, y, size[ 0 ], y, fill=color, tags='grid',
                           state='disabled' )
        c.tag_lower( 'grid' )

    def contentBBox( self ):
        "Bounding box of nodes and links (excludes grid/hints)."
        return self.canvas.bbox( *self.contentTags )

    def updateScrollRegion( self ):
        "Update canvas scroll region to hold everything."
        c = self.canvas
        bbox = self.contentBBox()
        self.lastContentBBox = bbox
        width, height = c.winfo_width(), c.winfo_height()
        if bbox is not None:
            width = max( width, bbox[ 2 ] + 60 )
            height = max( height, bbox[ 3 ] + 60 )
        c.configure( scrollregion=( 0, 0, width, height ) )
        self.drawGrid( width, height )
        self.drawHint()

    def drawHint( self ):
        "Show a friendly hint on an empty canvas."
        c = self.canvas
        if getattr( self, 'itemToWidget', None ):
            c.delete( 'hint' )
            return
        cx = c.canvasx( c.winfo_width() / 2 )
        cy = c.canvasy( c.winfo_height() / 2 )
        if not c.find_withtag( 'hint' ):
            c.create_text( cx, cy - 14, text='Your canvas is empty',
                           fill=Theme.muted, font=Theme.font( 5, 'bold' ),
                           tags=( 'hint', 'hintTitle' ), state='disabled' )
            c.create_text( cx, cy + 16,
                           text='Drag a device from the toolbar onto the canvas '
                                '(or pick a tool and click here).\n'
                                'Shift+drag from one device to another to link '
                                'them, then press Run.',
                           fill='#94A3B8', font=Theme.font( 0 ),
                           justify=CENTER, tags=( 'hint', 'hintBody' ),
                           state='disabled' )
            c.create_rectangle( 0, 0, 0, 0, fill=Theme.canvasBg, outline='',
                                tags=( 'hint', 'hintBox' ), state='disabled' )
        else:
            c.coords( 'hintTitle', cx, cy - 14 )
            c.coords( 'hintBody', cx, cy + 16 )
        x1, y1, x2, y2 = c.bbox( 'hintTitle', 'hintBody' )
        c.coords( 'hintBox', x1 - 24, y1 - 16, x2 + 24, y2 + 16 )
        c.tag_raise( 'hintTitle' )
        c.tag_raise( 'hintBody' )

    def canvasx( self, x_root ):
        "Convert root x coordinate to canvas coordinate."
        c = self.canvas
        return c.canvasx( x_root ) - c.winfo_rootx()

    def canvasy( self, y_root ):
        "Convert root y coordinate to canvas coordinate."
        c = self.canvas
        return c.canvasy( y_root ) - c.winfo_rooty()

    # Toolbar

    def styleToolButton( self, toolName, active ):
        b = self.buttons.get( toolName )
        if b is None:
            return
        if active:
            b.configure( bg=Theme.accentSoft, fg=Theme.accent,
                         activebackground=Theme.accentSoft,
                         activeforeground=Theme.accent,
                         highlightbackground=Theme.accent,
                         font=Theme.font( -1, 'bold' ) )
        else:
            b.configure( bg=Theme.surface, fg=Theme.text,
                         activebackground=Theme.hoverSoft,
                         activeforeground=Theme.text,
                         highlightbackground=Theme.surface,
                         font=Theme.font( -1 ) )

    def activate( self, toolName ):
        "Activate a tool and press its button."
        # Placement tools are unavailable while the network runs
        if ( toolName != 'Select' and toolName in self.buttons and
             self.buttons[ toolName ][ 'state' ] == 'disabled' ):
            return
        # Abandon a half-drawn link
        if getattr( self, 'link', None ) is not None and self.active == 'NetLink':
            self.releaseNetLink( None )
        # Adjust button appearance
        if self.active:
            self.styleToolButton( self.active, False )
        self.styleToolButton( toolName, True )
        # Activate dynamic bindings
        self.active = toolName
        self.activateCursor()
        self.toolLabel.configure( text=self.toolLabelFor( toolName ) )
        self.hintLabel.configure( text=self.toolHints.get( toolName, '' ) )

    def activateCursor( self ):
        "Set canvas and node cursors to match the active tool."
        canvasCursor, nodeCursor = self.cursorsFor( self.active )
        try:
            self.canvas.configure( cursor=canvasCursor )
            for widget in self.itemToWidget.values():
                widget.configure( cursor=nodeCursor )
        except TclError:
            pass

    @staticmethod
    def cursorsFor( tool ):
        "(canvas cursor, node cursor) for a tool."
        if tool == 'Select':
            return 'arrow', 'hand2'
        if tool == 'NetLink':
            return 'arrow', 'crosshair'
        return 'tcross', 'arrow'

    def escape( self ):
        "Cancel current operation and return to the Select tool."
        self.cancelToolDrag()
        self.setGroup( () )
        self.releaseNetLink( None )
        self.activate( 'Select' )
        self.selectItem( None )

    @staticmethod
    def createToolTip(widget, text):
        toolTip = ToolTip(widget)
        def enter(_event):
            toolTip.showtip(text)
        def leave(_event):
            toolTip.hidetip()
        widget.bind('<Enter>', enter, add='+')
        widget.bind('<Leave>', leave, add='+')
        widget.bind('<ButtonPress>', leave, add='+')

    def createToolbar( self ):
        "Create and return our toolbar frame."

        outer = Frame( self, bg=Theme.border )
        toolbar = Frame( outer, bg=Theme.surface, padx=8, pady=10 )
        toolbar.pack( fill='both', expand=True, padx=( 0, 1 ) )

        Label( toolbar, text='TOOLS', bg=Theme.surface, fg=Theme.muted,
               font=Theme.font( -2, 'bold' ), anchor='w' ).pack(
                   fill='x', padx=4, pady=( 0, 6 ) )

        # Tools
        for i, tool in enumerate( self.tools ):
            cmd = partial( self.toolCommand, tool )
            b = Button( toolbar, text=self.toolLabelFor( tool ),
                        font=self.smallFont, command=cmd,
                        relief='flat', bd=0, highlightthickness=1,
                        highlightbackground=Theme.surface,
                        highlightcolor=Theme.accent,
                        bg=Theme.surface, fg=Theme.text,
                        activebackground=Theme.hoverSoft,
                        cursor='hand2', padx=4, pady=6 )
            if tool in self.images:
                b.config( image=self.images[ tool ], compound='top',
                          width=76 )
            else:
                b.config( width=9 )
            tip = '%s   [%d]' % ( self.toolTips.get( tool, tool ), i + 1 )
            if tool in self.placementTools:
                tip += '\nDrag onto the canvas to place'
            self.createToolTip( b, tip )
            # Hover effect for every tool; drag-and-drop for placement tools
            b.bind( '<Enter>', lambda _e, t=tool: self.toolHover( t, True ),
                    add='+' )
            b.bind( '<Leave>', lambda _e, t=tool: self.toolHover( t, False ),
                    add='+' )
            if tool in self.placementTools:
                b.bind( '<ButtonPress-1>', partial( self.toolDragStart, tool ),
                        add='+' )
                b.bind( '<B1-Motion>', partial( self.toolDragMove, tool ),
                        add='+' )
                b.bind( '<ButtonRelease-1>', partial( self.toolDragEnd, tool ),
                        add='+' )
            b.pack( fill='x', pady=1 )
            self.buttons[ tool ] = b
        self.activate( self.tools[ 0 ] )

        # Legend
        self.legend = Frame( toolbar, bg=Theme.surface )
        Frame( self.legend, height=1, bg=Theme.border ).pack( fill='x', pady=10 )
        Label( self.legend, text='LINKS', bg=Theme.surface, fg=Theme.muted,
               font=Theme.font( -2, 'bold' ), anchor='w' ).pack(
                   fill='x', padx=4, pady=( 0, 4 ) )
        legend = Canvas( self.legend, width=84, height=40, bg=Theme.surface,
                         highlightthickness=0, bd=0 )
        legend.create_line( 6, 11, 30, 11, fill=Theme.dataLink,
                            width=Theme.linkWidth, capstyle='round' )
        legend.create_text( 36, 11, text='Data', anchor='w',
                            fill=Theme.muted, font=Theme.font( -2 ) )
        legend.create_line( 6, 29, 30, 29, fill=Theme.controlLink,
                            width=Theme.linkWidth, dash=( 6, 4 ) )
        legend.create_text( 36, 29, text='Control', anchor='w',
                            fill=Theme.muted, font=Theme.font( -2 ) )
        legend.pack( anchor='w', padx=4 )
        self.legend.pack( fill='x' )

        return outer

    def setToolsEnabled( self, enabled ):
        for tool in self.tools:
            if tool == 'Select':
                continue
            self.buttons[ tool ].config( state='normal' if enabled else 'disabled' )

    # Drag and drop from the toolbar onto the canvas

    def toolCommand( self, tool ):
        "Button command: pick the tool (unless the press was really a drag)."
        if self.toolDragMoved:
            self.toolDragMoved = False
            return
        self.activate( tool )

    def toolHover( self, tool, on ):
        "Hover effect for toolbar buttons."
        b = self.buttons.get( tool )
        if b is None or tool == self.active or b[ 'state' ] == 'disabled':
            return
        b.configure( bg=Theme.hoverSoft if on else Theme.surface,
                     highlightbackground=( Theme.hoverRing if on
                                           else Theme.surface ) )

    def toolDragStart( self, tool, event ):
        "Remember where a toolbar press began."
        self.toolDragMoved = False
        self.toolDragging = False
        if self.buttons[ tool ][ 'state' ] == 'disabled' or self.net is not None:
            self.toolDragTool = None
            return
        self.toolDragTool = tool
        self.toolDragOrigin = ( event.x_root, event.y_root )

    def toolDragMove( self, tool, event ):
        "Carry a 'ghost' of the tool with the pointer and mark the drop spot."
        if self.toolDragTool != tool:
            return
        if not self.toolDragging:
            ox, oy = self.toolDragOrigin
            if abs( event.x_root - ox ) < 6 and abs( event.y_root - oy ) < 6:
                return
            self.toolDragging = self.toolDragMoved = True
            self.createDragGhost( tool )
            self.buttons[ tool ].configure( cursor='fleur' )
            self.hintLabel.configure(
                text='Drop on the canvas to add a %s  ·  Esc to cancel' %
                self.toolLabelFor( tool ).lower() )
        self.moveDragGhost( event.x_root, event.y_root )
        self.updateDropTarget( tool, event.x_root, event.y_root )

    def toolDragEnd( self, tool, event ):
        "Drop the tool: add a node if released over the canvas."
        if self.toolDragTool != tool:
            return
        dragging = self.toolDragging
        self.cancelToolDrag()
        if dragging and self.overCanvas( event.x_root, event.y_root ):
            self.dropNode( tool, event.x_root, event.y_root )

    def cancelToolDrag( self ):
        "Tidy up after (or abandon) a toolbar drag."
        wasDragging = self.toolDragging
        if self.toolGhost is not None:
            try:
                self.toolGhost.destroy()
            except TclError:
                pass
            self.toolGhost = None
        try:
            self.canvas.delete( 'dropzone' )
            if self.toolDragTool in self.buttons:
                self.buttons[ self.toolDragTool ].configure( cursor='hand2' )
            if wasDragging:
                self.hintLabel.configure(
                    text=self.toolHints.get( self.active, '' ) )
        except TclError:
            pass
        self.toolDragging = False
        self.toolDragTool = None

    def overCanvas( self, x_root, y_root ):
        "Is a root-window point over the editing canvas?"
        c = self.canvas
        x, y = x_root - c.winfo_rootx(), y_root - c.winfo_rooty()
        return 0 <= x < c.winfo_width() and 0 <= y < c.winfo_height()

    def createDragGhost( self, tool ):
        "A small floating card that follows the pointer while dragging."
        g = Toplevel( self.top, bg=Theme.accent )
        g.wm_overrideredirect( True )
        for attr, value in ( ( '-topmost', True ), ( '-alpha', 0.9 ) ):
            try:
                g.attributes( attr, value )
            except TclError:
                pass
        card = Frame( g, bg=Theme.surface, padx=10, pady=6 )
        card.pack( padx=2, pady=2 )
        if tool in self.images:
            Label( card, image=self.images[ tool ], bg=Theme.surface ).pack()
        Label( card, text=self.toolLabelFor( tool ), bg=Theme.surface,
               fg=Theme.text, font=Theme.font( -1, 'bold' ) ).pack()
        self.toolGhost = g

    def moveDragGhost( self, x_root, y_root ):
        "Keep the ghost just below and right of the pointer."
        if self.toolGhost is not None:
            self.toolGhost.wm_geometry( '+%d+%d' % ( x_root + 16, y_root + 16 ) )

    def updateDropTarget( self, tool, x_root, y_root ):
        "Show a dashed drop zone and a target ring while over the canvas."
        c = self.canvas
        if not self.overCanvas( x_root, y_root ):
            c.delete( 'dropzone' )
            return
        x = c.canvasx( x_root - c.winfo_rootx() )
        y = c.canvasy( y_root - c.winfo_rooty() )
        x, y = self.snapPoint( x, y )
        if not c.find_withtag( 'dropzone' ):
            opts = dict( state='disabled', tags=( 'dropzone', ) )
            c.create_rectangle( 0, 0, 0, 0, outline=Theme.accent, width=2,
                                dash=( 6, 4 ), **dict( opts, tags=( 'dropzone', 'dropFrame' ) ) )
            c.create_oval( 0, 0, 0, 0, outline=Theme.accent, width=2,
                           fill=Theme.accentSoft, stipple='gray50',
                           **dict( opts, tags=( 'dropzone', 'dropRing' ) ) )
            c.create_text( 0, 0, text='', fill=Theme.accent,
                           font=Theme.font( -1, 'bold' ),
                           **dict( opts, tags=( 'dropzone', 'dropLabel' ) ) )
        c.coords( 'dropFrame', c.canvasx( 3 ), c.canvasy( 3 ),
                  c.canvasx( c.winfo_width() - 3 ),
                  c.canvasy( c.winfo_height() - 3 ) )
        c.coords( 'dropRing', x - 36, y - 30, x + 36, y + 30 )
        c.coords( 'dropLabel', x, y - 46 )
        c.itemconfigure( 'dropLabel',
                         text='Drop to add %s' % self.toolLabelFor( tool ).lower() )
        c.tag_raise( 'dropzone' )

    def dropNode( self, tool, x_root, y_root ):
        "Create the dragged node where it was dropped."
        c = self.canvas
        x = x_root - c.winfo_rootx()
        y = y_root - c.winfo_rooty()
        x = max( 45, min( c.winfo_width() - 45, x ) )
        y = max( 40, min( c.winfo_height() - 40, y ) )
        self.newNode( tool, DropEvent( x, y ) )
        if self.active in self.placementTools:
            self.activate( 'Select' )
        self.pulseNode( self.selection )

    def pulseNode( self, item ):
        "Briefly flash a node's ring (feedback after dropping it)."
        widget = self.itemToWidget.get( item )
        if widget is None:
            return
        try:
            widget.configure( highlightbackground=Theme.success,
                              highlightcolor=Theme.success )
        except TclError:
            return
        self.after( 450, lambda: self.styleNode( item ) )

    @staticmethod
    def dashboardNetRunning():
        "True if the metric-router dashboard's own Mininet (run_topo.py) is up."
        try:
            return bool( quietRun( 'pgrep -f run_topo.py' ).strip() )
        except Exception:  # pylint: disable=broad-except
            return False

    @staticmethod
    def ensureOvs():
        "Start Open vSwitch if it is not running (WSL does not start services at boot)."
        quiet = ' >/dev/null 2>&1'
        if call( 'ovs-vsctl --timeout=3 show' + quiet, shell=True ) == 0:
            return
        info( '*** Open vSwitch is not running; starting it\n' )
        call( 'service openvswitch-switch start' + quiet, shell=True )
        if call( 'ovs-vsctl --timeout=5 show' + quiet, shell=True ) != 0:
            raise Exception( 'Open vSwitch is not running and could not be '
                             'started. In a WSL terminal run:\n\n'
                             '    sudo service openvswitch-switch start' )

    @staticmethod
    def leftoverProblem( msg ):
        "Mininet's error when interfaces/switches from an earlier run still exist."
        return ( 'File exists' in msg or 'interface pair' in msg
                 or 'already exists' in msg )

    def doRun( self, retried=False ):
        "Run command."
        if self.net is not None:
            return
        self.activate( 'Select' )
        self.setToolsEnabled( False )
        self.updateRunState( 'starting' )
        self.top.configure( cursor='watch' )
        self.update_idletasks()
        retry = False
        try:
            self.ensureOvs()
            self.start()
        except ( Exception, SystemExit ) as e:  # pylint: disable=broad-except
            if isinstance( e, SystemExit ):
                # Mininet exits (e.g. when not run as root); keep the editor
                msg = ( 'Mininet aborted while starting the network.\n\n'
                        'MiniEdit must be run as root (sudo) to start a '
                        'network. See the terminal for details.' )
            else:
                msg = str( e ).strip()
            warn( 'MiniEdit: failed to start network: %s\n' % msg )
            try:
                self.stop()
            except ( Exception, SystemExit ):  # pylint: disable=broad-except
                self.net = None
            self.setToolsEnabled( True )
            if self.leftoverProblem( msg ) and self.dashboardNetRunning():
                showerror(
                    title='Another Mininet network is running',
                    message='The dashboard\'s Mininet is already running a '
                            'network with these switch and host names, so '
                            'MiniEdit cannot create them again.\n\n'
                            'You do not need Run here: save this topology, '
                            'import it in the dashboard and use the '
                            'dashboard\'s Mininet Start.\n\n'
                            'To run it from MiniEdit instead, first click '
                            'Mininet > Stop in the dashboard.\n\n'
                            '(Mininet said: %s)' % msg, parent=self.top )
            elif self.leftoverProblem( msg ) and not retried:
                retry = askyesno(
                    title='Leftovers from an earlier run',
                    message='Interfaces from an earlier Mininet run are still '
                            'there (it was probably closed without Stop), so '
                            'the network cannot be created.\n\n'
                            'Clean them up (same as "sudo mn -c") and start '
                            'again?\n\n(Mininet said: %s)' % msg,
                    parent=self.top )
            else:
                showerror( title='Could not start network', message=msg,
                           parent=self.top )
        finally:
            self.top.configure( cursor='' )
            self.updateRunState()
        if retry:
            self.updateRunState( 'starting' )
            self.top.configure( cursor='watch' )
            self.update_idletasks()
            try:
                from mininet.clean import cleanup
                cleanup()
            except ( Exception, SystemExit ) as e:  # pylint: disable=broad-except
                warn( 'MiniEdit: cleanup failed: %s\n' % e )
            finally:
                self.top.configure( cursor='' )
                self.updateRunState()
            self.doRun( retried=True )

    def doStop( self ):
        "Stop command."
        if self.net is not None:
            self.updateRunState( 'stopping' )
            self.top.configure( cursor='watch' )
            self.update_idletasks()
        try:
            self.stop()
        finally:
            self.top.configure( cursor='' )
            self.setToolsEnabled( True )
            self.updateRunState()

    def updateRunState( self, state=None ):
        "Reflect network state in the header."
        if state is None:
            state = 'running' if self.net is not None else 'stopped'
        pills = {
            'stopped': ( u'●  Stopped', Theme.headerMuted ),
            'starting': ( u'●  Starting…', '#FBBF24' ),
            'stopping': ( u'●  Stopping…', '#FBBF24' ),
            'running': ( u'●  Running', '#4ADE80' ) }
        text, color = pills.get( state, pills[ 'stopped' ] )
        self.statePill.configure( text=text, fg=color )
        running = state != 'stopped'
        self.runButton.configure(
            state='disabled' if running else 'normal',
            bg=Theme.neutral if running else Theme.success )
        self.stopButton.configure(
            state='normal' if running else 'disabled',
            bg=Theme.danger if running else Theme.neutral )
        if state == 'stopped':
            self.downLinks.clear()
        self.refreshLinkLights()

    @staticmethod
    def plural( n, word ):
        return '%d %s%s' % ( n, word, '' if n == 1 else 's' )

    def updateStatus( self ):
        "Refresh node/link counts and the empty-canvas hint."
        counts = { 'Host': 0, 'Switch': 0, 'LegacySwitch': 0,
                   'LegacyRouter': 0, 'Controller': 0 }
        for item in self.itemToWidget:
            for tag in self.canvas.gettags( item ):
                if tag in counts:
                    counts[ tag ] += 1
        links = getattr( self, 'links', {} )
        parts = [ self.plural( counts[ 'Host' ], 'host' ),
                  self.plural( counts[ 'Switch' ] + counts[ 'LegacySwitch' ],
                               'switch' ).replace( 'switchs', 'switches' ) ]
        if counts[ 'LegacyRouter' ]:
            parts.append( self.plural( counts[ 'LegacyRouter' ], 'router' ) )
        parts.append( self.plural( counts[ 'Controller' ], 'controller' ) )
        parts.append( self.plural( len( links ), 'link' ) )
        self.countLabel.configure( text=u'  ·  '.join( parts ) )
        self.infoLabel.configure( text=self.selectionInfo() )

    # Editing helpers: snapping, multi-selection, link lights

    def snapPoint( self, x, y ):
        "Snap a canvas point to the grid when snapping is on."
        if not self.snapOn:
            return x, y
        s = self.gridStep
        return round( x / float( s ) ) * s, round( y / float( s ) ) * s

    def toggleSnap( self ):
        "Turn snap-to-grid on or off."
        self.snapOn = not self.snapOn
        self.snapLabel.configure( text='Snap: on' if self.snapOn else 'Snap: off',
                                  fg=Theme.accent if self.snapOn else Theme.muted )

    def setGroup( self, items ):
        "Replace the set of multi-selected nodes."
        old, self.group = self.group, set( items )
        for item in set( old ) | self.group:
            self.styleNode( item )

    def selectAll( self ):
        "Select every node."
        self.selectItem( None )
        self.setGroup( self.itemToWidget.keys() )

    def toggleGroup( self, event ):
        "Ctrl+click: add a node to (or remove it from) the multi-selection."
        item = self.widgetToItem.get( event.widget )
        if item is None:
            return
        group = set( self.group )
        if not group and self.selection in self.itemToWidget:
            group.add( self.selection )
        group ^= set( [ item ] )
        self.selectItem( None )
        self.setGroup( group )

    def selectionInfo( self ):
        "One-line description of what is selected (for the status bar)."
        items = [ i for i in self.group if i in self.itemToWidget ]
        if len( items ) > 1:
            return u'%d selected' % len( items )
        item = items[ 0 ] if items else self.selection
        if item in self.itemToWidget:
            w = self.itemToWidget[ item ]
            tags = self.canvas.gettags( item )
            kind = next( ( self.nodeKinds[ t ] for t in tags
                           if t in self.nodeKinds ), 'Node' )
            return u'%s  ·  %s  ·  %s' % ( w[ 'text' ], kind,
                                           self.plural( len( w.links ), 'link' ) )
        if item in self.links:
            info = self.links[ item ]
            text = u'Link %s ↔ %s' % ( info[ 'src' ][ 'text' ],
                                       info[ 'dest' ][ 'text' ] )
            return text + ( u'  (down)' if item in self.downLinks else u'' )
        return u''

    def moveNode( self, item, x, y ):
        "Move a node, keeping its links and link lights attached."
        c = self.canvas
        c.coords( item, x, y )
        widget = self.itemToWidget[ item ]
        for dest, link in widget.links.items():
            x1, y1 = c.coords( self.widgetToItem[ dest ] )
            c.coords( link, x, y, x1, y1 )
            self.placeLinkLights( link )

    def makeLinkLights( self, link ):
        "Packet-Tracer-style status dots at both ends of a link."
        for _end in ( 0, 1 ):
            self.canvas.create_oval( 0, 0, 0, 0, fill=Theme.lightOff,
                                     outline=Theme.canvasBg, width=2,
                                     tags=( 'linklight', 'light%d' % link ),
                                     state='disabled' )
        self.placeLinkLights( link )
        self.refreshLinkLights()

    def placeLinkLights( self, link ):
        "Put the two dots just outside the nodes the link connects."
        c = self.canvas
        coords = c.coords( link )
        if len( coords ) < 4:
            return
        x1, y1, x2, y2 = coords[ :4 ]
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot( dx, dy ) or 1.0
        d = min( 52.0, length / 3.0 )
        ux, uy = dx / length, dy / length
        ends = ( ( x1 + ux * d, y1 + uy * d ), ( x2 - ux * d, y2 - uy * d ) )
        for dot, ( px, py ) in zip( c.find_withtag( 'light%d' % link ), ends ):
            c.coords( dot, px - 5, py - 5, px + 5, py + 5 )

    def refreshLinkLights( self ):
        "Grey while editing, green while running, red for links set down."
        for link in self.links:
            if link in self.downLinks:
                color = Theme.lightDown
            elif self.net is not None:
                color = Theme.lightOn
            else:
                color = Theme.lightOff
            self.canvas.itemconfigure( 'light%d' % link, fill=color )

    def tick( self ):
        "Periodic, cheap UI refresh."
        try:
            self.updateStatus()
            if self.contentBBox() != self.lastContentBBox:
                self.updateScrollRegion()
            else:
                self.drawHint()
        except TclError:
            return
        self.after( 400, self.tick )

    def addNode( self, node, nodeNum, x, y, name=None):
        "Add a new node to our canvas."
        if node == 'Switch':
            self.switchCount += 1
        if node == 'Host':
            self.hostCount += 1
        if node == 'Controller':
            self.controllerCount += 1
        if name is None:
            name = self.nodePrefixes[ node ] + nodeNum
        self.addNamedNode(node, name, x, y)

    def addNamedNode( self, node, name, x, y):
        "Add a new node to our canvas."
        icon = self.nodeIcon( node, name )
        item = self.canvas.create_window( x, y, anchor='c', window=icon,
                                          tags=node )
        self.widgetToItem[ icon ] = item
        self.itemToWidget[ item ] = icon
        icon.links = {}

    def convertJsonUnicode(self, text):
        "Some part of Mininet don't like Unicode"
        if sys.version_info[0] >= 3:
            # str is already unicode; encoding would turn every key and
            # value into bytes and break loading saved topologies
            return text
        unicode = globals().get( 'unicode', str )
        if isinstance(text, dict):
            return {self.convertJsonUnicode(key): self.convertJsonUnicode(value) for key, value in text.items()}
        if isinstance(text, list):
            return [self.convertJsonUnicode(element) for element in text]
        if isinstance(text, unicode):  # pylint: disable=undefined-variable
            return text.encode('utf-8')
        return text

    def loadTopology( self ):
        "Load command."
        c = self.canvas

        myFormats = [
            ('Mininet Topology','*.mn'),
            ('All Files','*'),
        ]
        f = tkFileDialog.askopenfile(filetypes=myFormats, mode='rb',
                                     initialdir=self.saveDir(),
                                     title='Open a topology')
        if f is None:
            return
        path = f.name
        f.close()
        self.openTopologyFile( path )

    def openTopologyFile( self, path, unsavedName=None ):
        """Load a .mn file onto the canvas. With unsavedName the canvas is treated
        as a new, not-yet-saved topology (Save asks where, suggesting that name)."""
        c = self.canvas
        f = open( path, 'rb' )  # pylint: disable=consider-using-with
        self.newTopology()
        loadedTopology = self.convertJsonUnicode(json.load(f))
        if unsavedName:
            self.suggestName = unsavedName
            self.setCurrentFile( None, label=unsavedName + '  (not saved yet)' )
        else:
            self.setCurrentFile( path )

        # Load application preferences
        if 'application' in loadedTopology:
            self.appPrefs.update(loadedTopology['application'])
            if "ovsOf10" not in self.appPrefs["openFlowVersions"]:
                self.appPrefs["openFlowVersions"]["ovsOf10"] = '0'
            if "ovsOf11" not in self.appPrefs["openFlowVersions"]:
                self.appPrefs["openFlowVersions"]["ovsOf11"] = '0'
            if "ovsOf12" not in self.appPrefs["openFlowVersions"]:
                self.appPrefs["openFlowVersions"]["ovsOf12"] = '0'
            if "ovsOf13" not in self.appPrefs["openFlowVersions"]:
                self.appPrefs["openFlowVersions"]["ovsOf13"] = '0'
            if "sflow" not in self.appPrefs:
                self.appPrefs["sflow"] = self.sflowDefaults
            if "netflow" not in self.appPrefs:
                self.appPrefs["netflow"] = self.nflowDefaults

        # Load controllers
        if 'controllers' in loadedTopology:
            if loadedTopology['version'] == '1':
                # This is old location of controller info
                hostname = 'c0'
                self.controllers = {}
                self.controllers[hostname] = loadedTopology['controllers']['c0']
                self.controllers[hostname]['hostname'] = hostname
                self.addNode('Controller', 0, float(30), float(30), name=hostname)
                icon = self.findWidgetByName(hostname)
                icon.bind('<Button-3>', self.do_controllerPopup )
            else:
                controllers = loadedTopology['controllers']
                for controller in controllers:
                    hostname = controller['opts']['hostname']
                    x = controller['x']
                    y = controller['y']
                    self.addNode('Controller', 0, float(x), float(y), name=hostname)
                    self.controllers[hostname] = controller['opts']
                    icon = self.findWidgetByName(hostname)
                    icon.bind('<Button-3>', self.do_controllerPopup )


        # Load hosts
        hosts = loadedTopology['hosts']
        for host in hosts:
            nodeNum = host['number']
            hostname = 'h'+nodeNum
            if 'hostname' in host['opts']:
                hostname = host['opts']['hostname']
            else:
                host['opts']['hostname'] = hostname
            if 'nodeNum' not in host['opts']:
                host['opts']['nodeNum'] = int(nodeNum)
            x = host['x']
            y = host['y']
            self.addNode('Host', nodeNum, float(x), float(y), name=hostname)

            # Fix JSON converting tuple to list when saving
            if 'privateDirectory' in host['opts']:
                newDirList = []
                for privateDir in host['opts']['privateDirectory']:
                    if isinstance( privateDir, list ):
                        newDirList.append((privateDir[0],privateDir[1]))
                    else:
                        newDirList.append(privateDir)
                host['opts']['privateDirectory'] = newDirList
            self.hostOpts[hostname] = host['opts']
            icon = self.findWidgetByName(hostname)
            icon.bind('<Button-3>', self.do_hostPopup )

        # Load switches
        switches = loadedTopology['switches']
        for switch in switches:
            nodeNum = switch['number']
            hostname = 's'+nodeNum
            if 'controllers' not in switch['opts']:
                switch['opts']['controllers'] = []
            if 'switchType' not in switch['opts']:
                switch['opts']['switchType'] = 'default'
            if 'hostname' in switch['opts']:
                hostname = switch['opts']['hostname']
            else:
                switch['opts']['hostname'] = hostname
            if 'nodeNum' not in switch['opts']:
                switch['opts']['nodeNum'] = int(nodeNum)
            x = switch['x']
            y = switch['y']
            if switch['opts']['switchType'] == "legacyRouter":
                self.addNode('LegacyRouter', nodeNum, float(x), float(y), name=hostname)
                icon = self.findWidgetByName(hostname)
                icon.bind('<Button-3>', self.do_legacyRouterPopup )
            elif switch['opts']['switchType'] == "legacySwitch":
                self.addNode('LegacySwitch', nodeNum, float(x), float(y), name=hostname)
                icon = self.findWidgetByName(hostname)
                icon.bind('<Button-3>', self.do_legacySwitchPopup )
            else:
                self.addNode('Switch', nodeNum, float(x), float(y), name=hostname)
                icon = self.findWidgetByName(hostname)
                icon.bind('<Button-3>', self.do_switchPopup )
            self.switchOpts[hostname] = switch['opts']

            # create links to controllers
            if int(loadedTopology['version']) > 1:
                controllers = self.switchOpts[hostname]['controllers']
                for controller in controllers:
                    dest = self.findWidgetByName(controller)
                    dx, dy = self.canvas.coords( self.widgetToItem[ dest ] )
                    self.link = self.canvas.create_line(float(x),
                                                        float(y),
                                                        dx,
                                                        dy,
                                                        width=4,
                                                        fill='red',
                                                        dash=(6, 4, 2, 4),
                                                        tag='link' )
                    c.itemconfig(self.link, tags=c.gettags(self.link)+('control',))
                    self.addLink( icon, dest, linktype='control' )
                    self.createControlLinkBindings()
                    self.link = self.linkWidget = None
            else:
                dest = self.findWidgetByName('c0')
                dx, dy = self.canvas.coords( self.widgetToItem[ dest ] )
                self.link = self.canvas.create_line(float(x),
                                                    float(y),
                                                    dx,
                                                    dy,
                                                    width=4,
                                                    fill='red',
                                                    dash=(6, 4, 2, 4),
                                                    tag='link' )
                c.itemconfig(self.link, tags=c.gettags(self.link)+('control',))
                self.addLink( icon, dest, linktype='control' )
                self.createControlLinkBindings()
                self.link = self.linkWidget = None

        # Load links
        links = loadedTopology['links']
        for link in links:
            srcNode = link['src']
            src = self.findWidgetByName(srcNode)
            sx, sy = self.canvas.coords( self.widgetToItem[ src ] )

            destNode = link['dest']
            dest = self.findWidgetByName(destNode)
            dx, dy = self.canvas.coords( self.widgetToItem[ dest]  )

            self.link = self.canvas.create_line( sx, sy, dx, dy, width=4,
                                             fill='blue', tag='link' )
            c.itemconfig(self.link, tags=c.gettags(self.link)+('data',))
            self.addLink( src, dest, linkopts=link['opts'] )
            self.createDataLinkBindings()
            self.link = self.linkWidget = None

        f.close()

    def findWidgetByName( self, name ):
        for widget in self.widgetToItem:
            if name ==  widget[ 'text' ]:
                return widget
        return None

    def newTopology( self ):
        "New command."
        self.setCurrentFile( None )
        for widget in tuple( self.widgetToItem ):
            self.deleteItem( self.widgetToItem[ widget ] )
        self.hostCount = 0
        self.switchCount = 0
        self.controllerCount = 0
        self.links = {}
        self.hostOpts = {}
        self.switchOpts = {}
        self.controllers = {}
        self.appPrefs["ipBase"]= self.defaultIpBase

    # Saving: always to a known place, always .mn, always tell the user where

    def saveDir( self ):
        cur = getattr( self, 'currentFile', None )
        return os.path.dirname( cur ) if cur else topologyDir()

    def setCurrentFile( self, path, label=None ):
        "Remember the file being edited and show it in the title bar."
        self.currentFile = os.path.abspath( path ) if path else None
        if self.currentFile or not label:
            self.suggestName = None
        title = self.appName
        if self.currentFile or label:
            title += u'  \u2014  ' + ( label or os.path.basename( self.currentFile ) )
        self.top.title( title )

    def openFromArgs( self ):
        """--open FILE [--unsaved-name NAME]: used by the dashboard to open its
        current topology for editing."""
        path = getattr( self.options, 'open', None )
        if not path:
            return
        try:
            self.openTopologyFile( path, self.options.unsaved_name )
        except Exception as e:  # pylint: disable=broad-except
            showerror( title='Could not open topology',
                       message='Opening %s failed:\n\n%s' % ( path, e ),
                       parent=self.top )
            return
        self.updateScrollRegion()
        if self.options.unsaved_name:
            self.flashHint( u'Opened the dashboard topology "%s". Click Save '
                            u'to keep your edits as a .mn file.'
                            % self.options.unsaved_name, 10000 )
        else:
            self.flashHint( u'Opened the dashboard topology from '
                            + ( windowsPath( path ) or path ), 10000 )

    def flashHint( self, text, ms=6000 ):
        "Show a message in the status bar for a few seconds."
        try:
            self.hintLabel.configure( text=text, fg=Theme.success )
            self.after( ms, lambda: self.hintLabel.configure(
                text=self.toolHints.get( self.active, '' ), fg=Theme.muted ) )
        except TclError:
            pass

    def namesProblem( self ):
        "Node names the metric-router dashboard cannot use (it needs s<N> / h<N>)."
        bad = []
        for widget, item in self.widgetToItem.items():
            tags = self.canvas.gettags( item )
            name = widget[ 'text' ]
            if 'Host' in tags and not re.match( r'^h\d+$', name ):
                bad.append( name )
            elif ( 'Switch' in tags or 'LegacySwitch' in tags ) and not re.match( r'^s\d+$', name ):
                bad.append( name )
        return bad

    def saveTopology( self, saveAs=False ):
        """Save command. Ctrl+S re-saves the open file; the first save (or Save As)
        asks for a name, starting in the project's topologies/ folder."""
        if not self.widgetToItem:
            showerror( title='Nothing to save',
                       message='The canvas is empty. Add switches and hosts first.',
                       parent=self.top )
            return
        bad = self.namesProblem()
        if bad and not askyesno(
                title='Names the dashboard cannot use',
                message='The dashboard needs switches named s1, s2, ... and hosts '
                        'named h1, h2, ...\n\nThese do not match: %s\n\n'
                        'Save anyway? (Double-click a node to rename it.)'
                        % ', '.join( sorted( bad ) ),
                parent=self.top ):
            return
        nolinks = self.linksProblem()
        if nolinks and not askyesno(
                title='Links without bandwidth or delay',
                message='These switch-to-switch links have no bandwidth or delay: %s\n\n'
                        'The routing controller needs both (right-click the link > Link Properties). '
                        'Without them the dashboard has to use 100 Mbit and 1 ms.\n\nSave anyway?'
                        % ', '.join( sorted( nolinks ) ),
                parent=self.top ):
            return

        fileName = None if saveAs else getattr( self, 'currentFile', None )
        firstSave = not fileName
        if not fileName:
            cur = getattr( self, 'currentFile', None )
            fileName = tkFileDialog.asksaveasfilename(
                filetypes=[ ( 'Mininet Topology', '*.mn' ), ( 'All Files', '*' ) ],
                title='Save the topology as...', parent=self.top,
                initialdir=self.saveDir(), defaultextension='.mn',
                initialfile=os.path.basename( cur ) if cur else
                ( getattr( self, 'suggestName', None ) or 'my_topology' ) + '.mn' )
            if not fileName:
                return  # cancelled
            if not fileName.lower().endswith( '.mn' ):
                fileName += '.mn'

        savingDictionary = {}
        if True:
            # Save Application preferences
            savingDictionary['version'] = '2'

            # Save Switches and Hosts
            hostsToSave = []
            switchesToSave = []
            controllersToSave = []
            for widget, item in self.widgetToItem.items():
                name = widget[ 'text' ]
                tags = self.canvas.gettags( item )
                x1, y1 = self.canvas.coords( item )
                if 'Switch' in tags or 'LegacySwitch' in tags or 'LegacyRouter' in tags:
                    nodeNum = self.switchOpts[name]['nodeNum']
                    nodeToSave = {'number':str(nodeNum),
                                  'x':str(x1),
                                  'y':str(y1),
                                  'opts':self.switchOpts[name] }
                    switchesToSave.append(nodeToSave)
                elif 'Host' in tags:
                    nodeNum = self.hostOpts[name]['nodeNum']
                    nodeToSave = {'number':str(nodeNum),
                                  'x':str(x1),
                                  'y':str(y1),
                                  'opts':self.hostOpts[name] }
                    hostsToSave.append(nodeToSave)
                elif 'Controller' in tags:
                    nodeToSave = {'x':str(x1),
                                  'y':str(y1),
                                  'opts':self.controllers[name] }
                    controllersToSave.append(nodeToSave)
                else:
                    raise Exception( "Cannot create mystery node: " + name )
            savingDictionary['hosts'] = hostsToSave
            savingDictionary['switches'] = switchesToSave
            savingDictionary['controllers'] = controllersToSave

            # Save Links
            linksToSave = []
            for link in self.links.values():
                src = link['src']
                dst = link['dest']
                linkopts = link['linkOpts']

                srcName, dstName = src[ 'text' ], dst[ 'text' ]
                linkToSave = {'src':srcName,
                              'dest':dstName,
                              'opts':linkopts}
                if link['type'] == 'data':
                    linksToSave.append(linkToSave)
            savingDictionary['links'] = linksToSave

            # Save Application preferences
            savingDictionary['application'] = self.appPrefs

            try:
                folder = os.path.dirname( os.path.abspath( fileName ) )
                if not os.path.isdir( folder ):
                    os.makedirs( folder )
                with open(fileName, 'w') as f:
                    f.write(
                        json.dumps(savingDictionary,
                                   sort_keys=True,
                                   indent=4, separators=(',', ': ')))
            except Exception as er:  # pylint: disable=broad-except
                warn( er, '\n' )
                showerror( title='Could not save',
                           message='Saving to\n%s\nfailed:\n\n%s' % ( fileName, er ),
                           parent=self.top )
                return

        self.setCurrentFile( fileName )
        full = os.path.abspath( fileName )
        win = windowsPath( full )
        self.flashHint( u'Saved \u2713  ' + ( win or full ) )
        info( '*** Saved topology to %s\n' % full )
        if firstSave:
            showinfo( title='Topology saved',
                      message='Saved to:\n%s%s\n\nIn the dashboard, click '
                              '"Import latest .mn" to load it.\n\nCtrl+S saves '
                              'again to this file; File > Save As saves a copy.'
                              % ( full, ( '\n\nIn Windows:\n' + win ) if win else '' ),
                      parent=self.top )

    def exportScript( self ):
        "Export command."
        myFormats = [
            ('Mininet Custom Topology','*.py'),
            ('All Files','*'),
        ]

        fileName = tkFileDialog.asksaveasfilename(filetypes=myFormats ,title="Export the topology as...")
        if len(fileName ) > 0:
            # debug( "Now saving under %s\n" % fileName )
            f = open(fileName, 'w')  # pylint: disable=consider-using-with

            f.write("#!/usr/bin/env python\n")
            f.write("\n")
            f.write("from mininet.net import Mininet\n")
            f.write("from mininet.node import Controller, RemoteController, OVSController\n")
            f.write("from mininet.node import CPULimitedHost, Host, Node\n")
            f.write("from mininet.node import OVSKernelSwitch, UserSwitch\n")
            f.write("from mininet.cli import CLI\n")
            f.write("from mininet.log import setLogLevel, info\n")
            f.write("from mininet.link import TCLink, Intf\n")
            f.write("from subprocess import call\n")

            inBandCtrl = False
            for widget, item in self.widgetToItem.items():
                name = widget[ 'text' ]
                tags = self.canvas.gettags( item )

                if 'Controller' in tags:
                    opts = self.controllers[name]
                    controllerType = opts['controllerType']
                    if controllerType == 'inband':
                        inBandCtrl = True

            if inBandCtrl:
                f.write("\n")
                f.write("class InbandController( RemoteController ):\n")
                f.write("\n")
                f.write("    def checkListening( self ):\n")
                f.write("        \"Overridden to do nothing.\"\n")
                f.write("        return\n")

            f.write("\n")
            f.write("def myNetwork():\n")
            f.write("\n")
            f.write("    net = Mininet( topo=None,\n")
            if len(self.appPrefs['dpctl']) > 0:
                f.write("                   listenPort="+self.appPrefs['dpctl']+",\n")
            f.write("                   build=False,\n")
            f.write("                   ipBase='"+self.appPrefs['ipBase']+"')\n")
            f.write("\n")
            f.write("    info( '*** Adding controller\\n' )\n")
            for widget, item in self.widgetToItem.items():
                name = widget[ 'text' ]
                tags = self.canvas.gettags( item )

                if 'Controller' in tags:
                    opts = self.controllers[name]
                    controllerType = opts['controllerType']
                    if 'controllerProtocol' in opts:
                        controllerProtocol = opts['controllerProtocol']
                    else:
                        controllerProtocol = 'tcp'
                    controllerIP = opts['remoteIP']
                    controllerPort = opts['remotePort']


                    f.write("    "+name+"=net.addController(name='"+name+"',\n")

                    if controllerType == 'remote':
                        f.write("                      controller=RemoteController,\n")
                        f.write("                      ip='"+controllerIP+"',\n")
                    elif controllerType == 'inband':
                        f.write("                      controller=InbandController,\n")
                        f.write("                      ip='"+controllerIP+"',\n")
                    elif controllerType == 'ovsc':
                        f.write("                      controller=OVSController,\n")
                    else:
                        f.write("                      controller=Controller,\n")

                    f.write("                      protocol='"+controllerProtocol+"',\n")
                    f.write("                      port="+str(controllerPort)+")\n")
                    f.write("\n")

            # Save Switches and Hosts
            f.write("    info( '*** Add switches\\n')\n")
            for widget, item in self.widgetToItem.items():
                name = widget[ 'text' ]
                tags = self.canvas.gettags( item )
                if 'LegacyRouter' in tags:
                    opts = self.switchOpts[name]
                    forward = '0' if opts.get('ipForward') == '0' else '1'
                    f.write("    "+name+" = net.addHost('"+name+"', cls=Node, ip='0.0.0.0')\n")
                    f.write("    "+name+".cmd('sysctl -w net.ipv4.ip_forward="+forward+"')\n")
                    for extInterface in opts.get('externalInterfaces', []):
                        f.write("    Intf( '"+extInterface+"', node="+name+" )\n")
                if 'LegacySwitch' in tags:
                    opts = self.switchOpts[name]
                    f.write("    "+name+" = net.addSwitch('"+name+"', cls=OVSKernelSwitch, failMode='standalone'")
                    if 'dpid' in opts:
                        f.write(", dpid='"+opts['dpid']+"'")
                    f.write(")\n")
                    for extInterface in opts.get('externalInterfaces', []):
                        f.write("    Intf( '"+extInterface+"', node="+name+" )\n")
                if 'Switch' in tags:
                    opts = self.switchOpts[name]
                    nodeNum = opts['nodeNum']
                    f.write("    "+name+" = net.addSwitch('"+name+"'")
                    if opts['switchType'] == 'default':
                        if self.appPrefs['switchType'] == 'ivs':
                            f.write(", cls=IVSSwitch")
                        elif self.appPrefs['switchType'] == 'user':
                            f.write(", cls=UserSwitch")
                        elif self.appPrefs['switchType'] == 'userns':
                            f.write(", cls=UserSwitch, inNamespace=True")
                        else:
                            f.write(", cls=OVSKernelSwitch")
                    elif opts['switchType'] == 'ivs':
                        f.write(", cls=IVSSwitch")
                    elif opts['switchType'] == 'user':
                        f.write(", cls=UserSwitch")
                    elif opts['switchType'] == 'userns':
                        f.write(", cls=UserSwitch, inNamespace=True")
                    else:
                        f.write(", cls=OVSKernelSwitch")
                    if 'dpctl' in opts:
                        f.write(", listenPort="+opts['dpctl'])
                    if 'dpid' in opts:
                        f.write(", dpid='"+opts['dpid']+"'")
                    f.write(")\n")
                    if 'externalInterfaces' in opts:
                        for extInterface in opts['externalInterfaces']:
                            f.write("    Intf( '"+extInterface+"', node="+name+" )\n")

            f.write("\n")
            f.write("    info( '*** Add hosts\\n')\n")
            for widget, item in self.widgetToItem.items():
                name = widget[ 'text' ]
                tags = self.canvas.gettags( item )
                if 'Host' in tags:
                    opts = self.hostOpts[name]
                    ip = None
                    defaultRoute = None
                    if 'defaultRoute' in opts and len(opts['defaultRoute']) > 0:
                        defaultRoute = "'via "+opts['defaultRoute']+"'"
                    else:
                        defaultRoute = 'None'
                    if 'ip' in opts and len(opts['ip']) > 0:
                        ip = opts['ip']
                    else:
                        nodeNum = self.hostOpts[name]['nodeNum']
                        ipBaseNum, prefixLen = netParse( self.appPrefs['ipBase'] )
                        ip = ipAdd(i=nodeNum, prefixLen=prefixLen, ipBaseNum=ipBaseNum)

                    if 'cores' in opts or 'cpu' in opts:
                        f.write("    "+name+" = net.addHost('"+name+"', cls=CPULimitedHost, ip='"+ip+"', defaultRoute="+defaultRoute+")\n")
                        if 'cores' in opts:
                            f.write("    "+name+".setCPUs(cores='"+opts['cores']+"')\n")
                        if 'cpu' in opts:
                            f.write("    "+name+".setCPUFrac(f="+str(opts['cpu'])+", sched='"+opts['sched']+"')\n")
                    else:
                        f.write("    "+name+" = net.addHost('"+name+"', cls=Host, ip='"+ip+"', defaultRoute="+defaultRoute+")\n")
                    if 'externalInterfaces' in opts:
                        for extInterface in opts['externalInterfaces']:
                            f.write("    Intf( '"+extInterface+"', node="+name+" )\n")
            f.write("\n")

            # Save Links
            f.write("    info( '*** Add links\\n')\n")
            for key,linkDetail in self.links.items():
                tags = self.canvas.gettags(key)
                if 'data' in tags:
                    optsExist = False
                    src = linkDetail['src']
                    dst = linkDetail['dest']
                    linkopts = linkDetail['linkOpts']
                    srcName, dstName = src[ 'text' ], dst[ 'text' ]
                    bw = ''
                    # delay = ''
                    # loss = ''
                    # max_queue_size = ''
                    linkOpts = "{"
                    if 'bw' in linkopts:
                        bw =  linkopts['bw']
                        linkOpts = linkOpts + "'bw':"+str(bw)
                        optsExist = True
                    if 'delay' in linkopts:
                        # delay =  linkopts['delay']
                        if optsExist:
                            linkOpts = linkOpts + ","
                        linkOpts = linkOpts + "'delay':'"+linkopts['delay']+"'"
                        optsExist = True
                    if 'loss' in linkopts:
                        if optsExist:
                            linkOpts = linkOpts + ","
                        linkOpts = linkOpts + "'loss':"+str(linkopts['loss'])
                        optsExist = True
                    if 'max_queue_size' in linkopts:
                        if optsExist:
                            linkOpts = linkOpts + ","
                        linkOpts = linkOpts + "'max_queue_size':"+str(linkopts['max_queue_size'])
                        optsExist = True
                    if 'jitter' in linkopts:
                        if optsExist:
                            linkOpts = linkOpts + ","
                        linkOpts = linkOpts + "'jitter':'"+linkopts['jitter']+"'"
                        optsExist = True
                    if 'speedup' in linkopts:
                        if optsExist:
                            linkOpts = linkOpts + ","
                        linkOpts = linkOpts + "'speedup':"+str(linkopts['speedup'])
                        optsExist = True

                    linkOpts = linkOpts + "}"
                    if optsExist:
                        f.write("    "+srcName+dstName+" = "+linkOpts+"\n")
                    f.write("    net.addLink("+srcName+", "+dstName)
                    if optsExist:
                        f.write(", cls=TCLink , **"+srcName+dstName)
                    f.write(")\n")

            f.write("\n")
            f.write("    info( '*** Starting network\\n')\n")
            f.write("    net.build()\n")

            f.write("    info( '*** Starting controllers\\n')\n")
            f.write("    for controller in net.controllers:\n")
            f.write("        controller.start()\n")
            f.write("\n")

            f.write("    info( '*** Starting switches\\n')\n")
            for widget, item in self.widgetToItem.items():
                name = widget[ 'text' ]
                tags = self.canvas.gettags( item )
                if 'Switch' in tags or 'LegacySwitch' in tags:
                    opts = self.switchOpts[name]
                    ctrlList = ",".join(opts['controllers'])
                    f.write("    net.get('"+name+"').start(["+ctrlList+"])\n")

            f.write("\n")

            f.write("    info( '*** Post configure switches and hosts\\n')\n")
            for widget, item in self.widgetToItem.items():
                tags = self.canvas.gettags( item )
                if 'LegacyRouter' in tags:
                    for line in self.legacyRouterScript( widget ):
                        f.write("    "+line+"\n")
                if 'LegacySwitch' in tags:
                    for line in self.legacySwitchScript( widget ):
                        f.write("    "+line+"\n")
            for widget, item in self.widgetToItem.items():
                name = widget[ 'text' ]
                tags = self.canvas.gettags( item )
                if 'Switch' in tags:
                    opts = self.switchOpts[name]
                    if opts['switchType'] == 'default':
                        if self.appPrefs['switchType'] == 'user':
                            if 'switchIP' in opts:
                                if len(opts['switchIP']) > 0:
                                    f.write("    "+name+".cmd('ifconfig "+name+" "+opts['switchIP']+"')\n")
                        elif self.appPrefs['switchType'] == 'userns':
                            if 'switchIP' in opts:
                                if len(opts['switchIP']) > 0:
                                    f.write("    "+name+".cmd('ifconfig lo "+opts['switchIP']+"')\n")
                        elif self.appPrefs['switchType'] == 'ovs':
                            if 'switchIP' in opts:
                                if len(opts['switchIP']) > 0:
                                    f.write("    "+name+".cmd('ifconfig "+name+" "+opts['switchIP']+"')\n")
                    elif opts['switchType'] == 'user':
                        if 'switchIP' in opts:
                            if len(opts['switchIP']) > 0:
                                f.write("    "+name+".cmd('ifconfig "+name+" "+opts['switchIP']+"')\n")
                    elif opts['switchType'] == 'userns':
                        if 'switchIP' in opts:
                            if len(opts['switchIP']) > 0:
                                f.write("    "+name+".cmd('ifconfig lo "+opts['switchIP']+"')\n")
                    elif opts['switchType'] == 'ovs':
                        if 'switchIP' in opts:
                            if len(opts['switchIP']) > 0:
                                f.write("    "+name+".cmd('ifconfig "+name+" "+opts['switchIP']+"')\n")
            for widget, item in self.widgetToItem.items():
                name = widget[ 'text' ]
                tags = self.canvas.gettags( item )
                if 'Host' in tags:
                    opts = self.hostOpts[name]
                    # Attach vlan interfaces
                    if 'vlanInterfaces' in opts:
                        for vlanInterface in opts['vlanInterfaces']:
                            f.write("    "+name+".cmd('vconfig add "+name+"-eth0 "+vlanInterface[1]+"')\n")
                            f.write("    "+name+".cmd('ifconfig "+name+"-eth0."+vlanInterface[1]+" "+vlanInterface[0]+"')\n")
                    # Run User Defined Start Command
                    if 'startCommand' in opts:
                        f.write("    "+name+".cmdPrint('"+opts['startCommand']+"')\n")
                if 'Switch' in tags:
                    opts = self.switchOpts[name]
                    # Run User Defined Start Command
                    if 'startCommand' in opts:
                        f.write("    "+name+".cmdPrint('"+opts['startCommand']+"')\n")

            # Configure NetFlow
            nflowValues = self.appPrefs['netflow']
            if len(nflowValues['nflowTarget']) > 0:
                nflowEnabled = False
                nflowSwitches = ''
                for widget, item in self.widgetToItem.items():
                    name = widget[ 'text' ]
                    tags = self.canvas.gettags( item )

                    if 'Switch' in tags:
                        opts = self.switchOpts[name]
                        if 'netflow' in opts:
                            if opts['netflow'] == '1':
                                nflowSwitches = nflowSwitches+' -- set Bridge '+name+' netflow=@MiniEditNF'
                                nflowEnabled=True
                if nflowEnabled:
                    nflowCmd = 'ovs-vsctl -- --id=@MiniEditNF create NetFlow '+ 'target=\\\"'+nflowValues['nflowTarget']+'\\\" '+ 'active-timeout='+nflowValues['nflowTimeout']
                    if nflowValues['nflowAddId'] == '1':
                        nflowCmd = nflowCmd + ' add_id_to_interface=true'
                    else:
                        nflowCmd = nflowCmd + ' add_id_to_interface=false'
                    f.write("    \n")
                    f.write("    call('"+nflowCmd+nflowSwitches+"', shell=True)\n")

            # Configure sFlow
            sflowValues = self.appPrefs['sflow']
            if len(sflowValues['sflowTarget']) > 0:
                sflowEnabled = False
                sflowSwitches = ''
                for widget, item in self.widgetToItem.items():
                    name = widget[ 'text' ]
                    tags = self.canvas.gettags( item )

                    if 'Switch' in tags:
                        opts = self.switchOpts[name]
                        if 'sflow' in opts:
                            if opts['sflow'] == '1':
                                sflowSwitches = sflowSwitches+' -- set Bridge '+name+' sflow=@MiniEditSF'
                                sflowEnabled=True
                if sflowEnabled:
                    sflowCmd = 'ovs-vsctl -- --id=@MiniEditSF create sFlow '+ 'target=\\\"'+sflowValues['sflowTarget']+'\\\" '+ 'header='+sflowValues['sflowHeader']+' '+ 'sampling='+sflowValues['sflowSampling']+' '+ 'polling='+sflowValues['sflowPolling']
                    f.write("    \n")
                    f.write("    call('"+sflowCmd+sflowSwitches+"', shell=True)\n")

            f.write("\n")
            f.write("    CLI(net)\n")
            for widget, item in self.widgetToItem.items():
                name = widget[ 'text' ]
                tags = self.canvas.gettags( item )
                if 'Host' in tags:
                    opts = self.hostOpts[name]
                    # Run User Defined Stop Command
                    if 'stopCommand' in opts:
                        f.write("    "+name+".cmdPrint('"+opts['stopCommand']+"')\n")
                if 'Switch' in tags or 'LegacyRouter' in tags or 'LegacySwitch' in tags:
                    opts = self.switchOpts[name]
                    # Run User Defined Stop Command
                    if 'stopCommand' in opts:
                        f.write("    "+name+".cmdPrint('"+opts['stopCommand']+"')\n")

            f.write("    net.stop()\n")
            f.write("\n")
            f.write("if __name__ == '__main__':\n")
            f.write("    setLogLevel( 'info' )\n")
            f.write("    myNetwork()\n")
            f.write("\n")


            f.close()


    # Generic canvas handler
    #
    # We could have used bindtags, as in nodeIcon, but
    # the dynamic approach used here
    # may actually require less code. In any case, it's an
    # interesting introspection-based alternative to bindtags.

    def canvasHandle( self, eventName, event ):
        "Generic canvas event handler"
        if self.active is None:
            return
        toolName = self.active
        handler = getattr( self, eventName + toolName, None )
        if handler is not None:
            handler( event )

    def clickCanvas( self, event ):
        "Canvas click handler."
        self.canvasHandle( 'click', event )

    def dragCanvas( self, event ):
        "Canvas drag handler."
        self.canvasHandle( 'drag', event )

    def releaseCanvas( self, event ):
        "Canvas mouse up handler."
        self.canvasHandle( 'release', event )

    # Currently the only items we can select directly are
    # links. Nodes are handled by bindings in the node icon.

    def findItem( self, x, y ):
        "Find items at a location in our canvas."
        c = self.canvas
        items = [ i for i in c.find_overlapping( x - 2, y - 2, x + 2, y + 2 )
                  if i in self.itemToWidget or i in self.links ]
        if len( items ) == 0:
            return None
        # Prefer nodes over links underneath them
        nodes = [ i for i in items if i in self.itemToWidget ]
        return nodes[ 0 ] if nodes else items[ -1 ]

    # Canvas bindings for Select, Host, Switch and Link tools

    def clickSelect( self, event ):
        "Select an item, or start a selection box on empty canvas."
        c = self.canvas
        cx, cy = c.canvasx( event.x ), c.canvasy( event.y )
        item = self.findItem( cx, cy )
        if item is not None:
            self.setGroup( () )
            self.selectItem( item )
            return
        additive = bool( event.state & 0x0005 )     # Shift or Ctrl
        if not additive:
            self.setGroup( () )
            self.selectItem( None )
        self.bandStart = ( cx, cy )
        self.bandBase = set( self.group )

    def dragSelect( self, event ):
        "Drag a selection box; nodes inside it join the selection."
        if self.bandStart is None:
            return
        c = self.canvas
        x0, y0 = self.bandStart
        x1, y1 = c.canvasx( event.x ), c.canvasy( event.y )
        if not c.find_withtag( 'band' ):
            c.create_rectangle( 0, 0, 0, 0, outline=Theme.accent, width=1,
                                dash=( 4, 3 ), tags='band', state='disabled' )
        c.coords( 'band', x0, y0, x1, y1 )
        left, right = sorted( ( x0, x1 ) )
        top, bottom = sorted( ( y0, y1 ) )
        inside = set()
        for item in self.itemToWidget:
            x, y = c.coords( item )
            if left <= x <= right and top <= y <= bottom:
                inside.add( item )
        self.setGroup( self.bandBase | inside )

    def releaseSelect( self, _event ):
        "Finish a selection box."
        if self.bandStart is None:
            return
        self.bandStart = None
        self.canvas.delete( 'band' )
        if len( self.group ) == 1:
            # A single node is just a normal selection
            only = next( iter( self.group ) )
            self.setGroup( () )
            self.selectItem( only )

    def deleteItem( self, item ):
        "Delete an item."
        # Don't delete while network is running
        if self.net is not None:
            return
        widget = self.itemToWidget.get( item )
        # Delete from model
        if item in self.links:
            self.deleteLink( item )
        if item in self.itemToWidget:
            self.deleteNode( item )
        # Delete from view
        self.canvas.delete( item )
        if widget is not None:
            widget.destroy()

    def deleteSelection( self, _event ):
        "Delete the selected item(s)."
        items = set( self.group )
        if self.selection is not None:
            items.add( self.selection )
        for item in items:
            self.deleteItem( item )
        self.setGroup( () )
        self.selectItem( None )

    def nodeIcon( self, node, name ):
        "Create a new node icon."
        icon = Button( self.canvas, image=self.images[ node ],
                       text=name, compound='top',
                       font=Theme.font( -1, 'bold' ),
                       bg=Theme.surface, fg=Theme.text,
                       activebackground=Theme.surface,
                       activeforeground=Theme.text,
                       relief='flat', bd=0, padx=8, pady=4,
                       highlightthickness=2,
                       highlightbackground=Theme.border,
                       highlightcolor=Theme.border,
                       takefocus=0, cursor=self.cursorsFor( self.active )[ 1 ] )
        # Unfortunately bindtags wants a tuple
        bindtags = [ str( self.nodeBindings ) ]
        bindtags += list( icon.bindtags() )
        icon.bindtags( tuple( bindtags ) )
        return icon

    def newNode( self, node, event ):
        "Add a new node to our canvas."
        c = self.canvas
        x, y = c.canvasx( event.x ), c.canvasy( event.y )
        x, y = self.snapPoint( x, y )
        name = self.nodePrefixes[ node ]
        if node == 'Switch':
            self.switchCount += 1
            name = self.nodePrefixes[ node ] + str( self.switchCount )
            self.switchOpts[name] = {}
            self.switchOpts[name]['nodeNum']=self.switchCount
            self.switchOpts[name]['hostname']=name
            self.switchOpts[name]['switchType']='default'
            self.switchOpts[name]['controllers']=[]
        if node == 'LegacyRouter':
            self.switchCount += 1
            name = self.nodePrefixes[ node ] + str( self.switchCount )
            self.switchOpts[name] = {}
            self.switchOpts[name]['nodeNum']=self.switchCount
            self.switchOpts[name]['hostname']=name
            self.switchOpts[name]['switchType']='legacyRouter'
        if node == 'LegacySwitch':
            self.switchCount += 1
            name = self.nodePrefixes[ node ] + str( self.switchCount )
            self.switchOpts[name] = {}
            self.switchOpts[name]['nodeNum']=self.switchCount
            self.switchOpts[name]['hostname']=name
            self.switchOpts[name]['switchType']='legacySwitch'
            self.switchOpts[name]['controllers']=[]
        if node == 'Host':
            self.hostCount += 1
            name = self.nodePrefixes[ node ] + str( self.hostCount )
            self.hostOpts[name] = {'sched':'host'}
            self.hostOpts[name]['nodeNum']=self.hostCount
            self.hostOpts[name]['hostname']=name
        if node == 'Controller':
            name = self.nodePrefixes[ node ] + str( self.controllerCount )
            ctrlr = { 'controllerType': 'ref',
                      'hostname': name,
                      'controllerProtocol': 'tcp',
                      'remoteIP': '127.0.0.1',
                      'remotePort': 6633}
            self.controllers[name] = ctrlr
            # We want to start controller count at 0
            self.controllerCount += 1

        icon = self.nodeIcon( node, name )
        item = self.canvas.create_window( x, y, anchor='c', window=icon,
                                          tags=node )
        self.widgetToItem[ icon ] = item
        self.itemToWidget[ item ] = icon
        self.selectItem( item )
        icon.links = {}
        if node == 'Switch':
            icon.bind('<Button-3>', self.do_switchPopup )
        if node == 'LegacyRouter':
            icon.bind('<Button-3>', self.do_legacyRouterPopup )
        if node == 'LegacySwitch':
            icon.bind('<Button-3>', self.do_legacySwitchPopup )
        if node == 'Host':
            icon.bind('<Button-3>', self.do_hostPopup )
        if node == 'Controller':
            icon.bind('<Button-3>', self.do_controllerPopup )

    def clickController( self, event ):
        "Add a new Controller to our canvas."
        self.newNode( 'Controller', event )

    def clickHost( self, event ):
        "Add a new host to our canvas."
        self.newNode( 'Host', event )

    def clickLegacyRouter( self, event ):
        "Add a new switch to our canvas."
        self.newNode( 'LegacyRouter', event )

    def clickLegacySwitch( self, event ):
        "Add a new switch to our canvas."
        self.newNode( 'LegacySwitch', event )

    def clickSwitch( self, event ):
        "Add a new switch to our canvas."
        self.newNode( 'Switch', event )

    def dragNetLink( self, event ):
        "Drag a link's endpoint to another node."
        if self.link is None:
            return
        # Since drag starts in widget, we use root coords
        x = self.canvasx( event.x_root )
        y = self.canvasy( event.y_root )
        c = self.canvas
        c.coords( self.link, self.linkx, self.linky, x, y )
        # Light up the node under the pointer: blue = ok, red = not allowed
        target = self.findItem( x, y )
        if target not in self.itemToWidget or target == self.linkItem:
            self.setHover( None )
        else:
            self.setHover( target, blocked=self.linkBlocked( target ) )

    def linkBlocked( self, target ):
        "True if the link being drawn may not end on item target."
        source, dest = self.linkWidget, self.itemToWidget.get( target )
        if source is None or dest is None or dest in source.links:
            return True
        kinds = ( 'Host', 'Switch', 'LegacySwitch', 'LegacyRouter',
                  'Controller' )
        def kind( item ):
            tags = self.canvas.gettags( item )
            return next( ( k for k in kinds if k in tags ), None )
        a, b = kind( self.linkItem ), kind( target )
        if a == 'Host' and b == 'Host':
            return True
        if 'Controller' in ( a, b ):
            return ( b if a == 'Controller' else a ) in (
                'Host', 'LegacyRouter', 'LegacySwitch', 'Controller' )
        return False

    def releaseNetLink( self, _event ):
        "Give up on the current link."
        if self.link is not None:
            self.canvas.delete( self.link )
        self.linkWidget = self.linkItem = self.link = None

    # Generic node handlers

    def createNodeBindings( self ):
        "Create a set of bindings for nodes."
        bindings = {
            '<ButtonPress-1>': self.clickNode,
            '<B1-Motion>': self.dragNode,
            '<ButtonRelease-1>': self.releaseNode,
            '<Enter>': self.enterNode,
            '<Leave>': self.leaveNode,
            '<ButtonPress-3>': self.rightClickNode,
            '<Double-Button-1>': self.doubleClickNode,
        }
        l = Label()  # lightweight-ish owner for bindings
        for event, binding in bindings.items():
            l.bind( event, binding )
        self.bindScrolling( l, self.canvas )
        return l

    def selectItem( self, item ):
        "Select an item and remember old selection."
        self.lastSelection = self.selection
        self.selection = item
        self.renderSelection()

    def renderSelection( self ):
        "Visually mark the current selection (node ring / bold link)."
        old, new = getattr( self, 'shownSelection', None ), self.selection
        if old == new:
            return
        for item, on in ( ( old, False ), ( new, True ) ):
            if item is None:
                continue
            try:
                if item in self.itemToWidget:
                    self.styleNode( item )
                elif item in getattr( self, 'links', {} ):
                    self.styleLink( item, self.links[ item ][ 'type' ], on )
            except TclError:
                pass
        self.shownSelection = new

    def styleNode( self, item ):
        "Colour a node by state: dragged > selected > hovered > normal."
        widget = self.itemToWidget.get( item )
        if widget is None:
            return
        hovered = item == self.hoverItem
        if item == self.dragItem:
            bg, ring = Theme.dragBg, Theme.dragRing
        elif hovered and self.hoverBlocked:
            bg, ring = Theme.dangerSoft, Theme.danger
        elif hovered and self.link is not None:
            # candidate end of the link being drawn
            bg, ring = Theme.hoverSoft, Theme.hoverRing
        elif item == self.selection or item in self.group:
            bg, ring = Theme.accentSoft, Theme.accent
        elif hovered:
            bg, ring = Theme.hoverSoft, Theme.hoverRing
        else:
            bg, ring = Theme.surface, Theme.border
        try:
            # activebackground matters: Tk paints it while the pointer is over
            widget.configure( bg=bg, activebackground=bg,
                              highlightbackground=ring, highlightcolor=ring )
        except TclError:
            pass

    def setHover( self, item, blocked=False ):
        "Move the hover highlight to item (or clear it with None)."
        old = self.hoverItem
        if old == item and self.hoverBlocked == blocked:
            return
        self.hoverItem, self.hoverBlocked = item, blocked
        for i in ( old, item ):
            if i is not None:
                self.styleNode( i )

    def styleLink( self, link, linkType, highlighted=False ):
        "Apply the modern style to a link line."
        color = Theme.controlLink if linkType == 'control' else Theme.dataLink
        self.canvas.itemconfig(
            link,
            fill=Theme.accent if highlighted else color,
            width=Theme.linkHoverWidth if highlighted else Theme.linkWidth,
            dash=( 6, 4 ) if linkType == 'control' else '',
            capstyle='round' )

    def doubleClickNode( self, event ):
        "Open properties (or a terminal, when running) for a node."
        item = self.widgetToItem.get( event.widget, None )
        if item is None or self.active == 'NetLink':
            return 'break'
        self.selectItem( item )
        tags = self.canvas.gettags( item )
        if self.net is not None:
            if 'Host' in tags or 'LegacyRouter' in tags:
                self.xterm()
        elif 'Host' in tags:
            self.hostDetails()
        elif 'Switch' in tags:
            self.switchDetails()
        elif 'LegacyRouter' in tags:
            self.legacyRouterDetails()
        elif 'LegacySwitch' in tags:
            self.legacySwitchDetails()
        elif 'Controller' in tags:
            self.controllerDetails()
        return 'break'

    nodeKinds = { 'Host': 'Host', 'Switch': 'OpenFlow switch',
                  'LegacySwitch': 'L2 switch', 'LegacyRouter': 'Router',
                  'Controller': 'Controller' }

    def nodeTip( self, widget, show ):
        "Show or hide the hover tooltip of a node."
        tip = getattr( widget, 'tip', None )
        if tip is None:
            tip = widget.tip = ToolTip( widget )
        if not show:
            tip.hidetip()
            return
        item = self.widgetToItem.get( widget )
        tags = self.canvas.gettags( item ) if item is not None else ()
        kind = next( ( self.nodeKinds[ t ] for t in tags
                       if t in self.nodeKinds ), 'Node' )
        if self.net is not None:
            hint = ( 'Double-click to open a terminal'
                     if ( 'Host' in tags or 'LegacyRouter' in tags )
                     else 'Right-click for options' )
        else:
            hint = 'Drag to move · double-click to edit'
        tip.showtip( '%s  ·  %s\n%s' % ( widget[ 'text' ], kind, hint ) )

    def enterNode( self, event ):
        "Hover effect: highlight the node under the pointer."
        item = self.widgetToItem.get( event.widget )
        if item is None or self.dragItem is not None or self.link is not None:
            return
        self.setHover( item )
        self.nodeTip( event.widget, True )

    def leaveNode( self, event ):
        "Remove the hover effect."
        self.nodeTip( event.widget, False )
        if self.hoverItem == self.widgetToItem.get( event.widget ):
            self.setHover( None )

    def rightClickNode( self, event ):
        "Select a node on right-click so its popup menu acts on it."
        self.nodeTip( event.widget, False )
        self.selectNode( event )

    def clickNode( self, event ):
        "Node click handler."
        self.nodeTip( event.widget, False )
        # Link tool, or Shift+drag with any tool (not while running)
        self.linking = bool( self.active == 'NetLink' or
                             ( event.state & 0x0001 and self.net is None ) )
        if self.linking:
            self.startLink( event )
        elif event.state & 0x0004:
            self.toggleGroup( event )               # Ctrl+click
        else:
            if self.widgetToItem.get( event.widget ) not in self.group:
                self.setGroup( () )
            self.selectNode( event )
            self.startNodeDrag( event )
        return 'break'

    def dragNode( self, event ):
        "Node drag handler."
        if self.linking:
            self.dragNetLink( event )
        else:
            self.dragNodeAround( event )

    def releaseNode( self, event ):
        "Node release handler."
        if self.linking:
            self.linking = False
            self.finishLink( event )
            self.setHover( None )
        item, self.dragItem = self.dragItem, None
        self.groupStart = {}
        if item is not None:
            try:
                event.widget.configure( cursor=self.cursorsFor( self.active )[ 1 ] )
            except TclError:
                pass
            self.styleNode( item )
        # Pointer still resting on a node? Keep its hover effect.
        try:
            under = event.widget.winfo_containing( event.x_root, event.y_root )
        except ( KeyError, TclError ):
            under = None
        self.setHover( self.widgetToItem.get( under ) )

    def startNodeDrag( self, event ):
        "Pick a node up, remembering where it was grabbed."
        item = self.widgetToItem.get( event.widget )
        if item is None:
            return
        x, y = self.canvas.coords( item )
        self.dragOffset = ( x - self.canvasx( event.x_root ),
                            y - self.canvasy( event.y_root ) )
        self.dragItem = item
        self.groupStart = {}
        if item in self.group:
            self.groupStart = dict( ( i, tuple( self.canvas.coords( i ) ) )
                                    for i in self.group
                                    if i in self.itemToWidget )
        self.canvas.tag_raise( item )
        event.widget.configure( cursor='fleur' )
        self.styleNode( item )

    # Specific node handlers

    def selectNode( self, event ):
        "Select the node that was clicked on."
        item = self.widgetToItem.get( event.widget, None )
        self.selectItem( item )

    def dragNodeAround( self, event ):
        "Drag a node (or the whole multi-selection) around the canvas."
        w = event.widget
        item = self.widgetToItem.get( w )
        if item is None:
            return
        # Keep the node under the spot it was grabbed (no jump to centre),
        # snap if asked, and keep it off the top-left edges of the canvas
        ox, oy = self.dragOffset if item == self.dragItem else ( 0, 0 )
        x, y = self.snapPoint( self.canvasx( event.x_root ) + ox,
                               self.canvasy( event.y_root ) + oy )
        x, y = max( 48, x ), max( 48, y )
        if self.groupStart and item in self.groupStart:
            sx, sy = self.groupStart[ item ]
            dx, dy = x - sx, y - sy
            for other, ( px, py ) in self.groupStart.items():
                self.moveNode( other, max( 48, px + dx ), max( 48, py + dy ) )
        else:
            self.moveNode( item, x, y )
        self.updateScrollRegion()

    def createControlLinkBindings( self ):
        "Create a set of bindings for nodes."
        # Link bindings
        # Selection still needs a bit of work overall
        # Callbacks ignore event

        def select( _event, link=self.link ):
            "Select item on mouse entry."
            self.selectItem( link )

        def highlight( _event, link=self.link ):
            "Highlight item on mouse entry."
            self.selectItem( link )

        def unhighlight( _event, link=self.link ):
            "Unhighlight item on mouse exit (it stays selected)."
            return

        self.styleLink( self.link, 'control' )

        self.canvas.tag_bind( self.link, '<Enter>', highlight )
        self.canvas.tag_bind( self.link, '<Leave>', unhighlight )
        self.canvas.tag_bind( self.link, '<ButtonPress-1>', select )

    def createDataLinkBindings( self ):
        "Create a set of bindings for nodes."
        # Link bindings
        # Selection still needs a bit of work overall
        # Callbacks ignore event

        def select( _event, link=self.link ):
            "Select item on mouse entry."
            self.selectItem( link )

        def highlight( _event, link=self.link ):
            "Highlight item on mouse entry."
            self.selectItem( link )

        def unhighlight( _event, link=self.link ):
            "Unhighlight item on mouse exit (it stays selected)."
            return

        self.styleLink( self.link, 'data' )

        self.canvas.tag_bind( self.link, '<Enter>', highlight )
        self.canvas.tag_bind( self.link, '<Leave>', unhighlight )
        self.canvas.tag_bind( self.link, '<ButtonPress-1>', select )
        self.canvas.tag_bind( self.link, '<Button-3>', self.do_linkPopup )


    def startLink( self, event ):
        "Start a new link."
        if event.widget not in self.widgetToItem:
            # Didn't click on a node
            return

        w = event.widget
        item = self.widgetToItem[ w ]
        x, y = self.canvas.coords( item )
        self.link = self.canvas.create_line( x, y, x, y, width=Theme.linkWidth,
                                             fill=Theme.accent, dash=( 4, 4 ),
                                             capstyle='round', tag='link' )
        self.canvas.tag_lower( self.link, item )
        self.linkx, self.linky = x, y
        self.linkWidget = w
        self.linkItem = item


    def finishLink( self, event ):
        "Finish creating a link"
        if self.link is None:
            return
        source = self.linkWidget
        c = self.canvas
        # Since we dragged from the widget, use root coords
        x, y = self.canvasx( event.x_root ), self.canvasy( event.y_root )
        target = self.findItem( x, y )
        dest = self.itemToWidget.get( target, None )
        if ( source is None or dest is None or source == dest
                or dest in source.links or source in dest.links ):
            self.releaseNetLink( event )
            return
        # For now, don't allow hosts to be directly linked
        stags = self.canvas.gettags( self.widgetToItem[ source ] )
        dtags = self.canvas.gettags( target )
        # TODO: Make this less confusing
        # pylint: disable=too-many-boolean-expressions
        if (('Host' in stags and 'Host' in dtags) or
           ('Controller' in dtags and 'LegacyRouter' in stags) or
           ('Controller' in stags and 'LegacyRouter' in dtags) or
           ('Controller' in dtags and 'LegacySwitch' in stags) or
           ('Controller' in stags and 'LegacySwitch' in dtags) or
           ('Controller' in dtags and 'Host' in stags) or
           ('Controller' in stags and 'Host' in dtags) or
           ('Controller' in stags and 'Controller' in dtags)):
            self.releaseNetLink( event )
            return

        # Set link type
        linkType='data'
        if 'Controller' in stags or 'Controller' in dtags:
            linkType='control'
            self.createControlLinkBindings()
        else:
            linkType='data'
            self.createDataLinkBindings()
        c.itemconfig(self.link, tags=c.gettags(self.link)+(linkType,))

        x, y = c.coords( target )
        c.coords( self.link, self.linkx, self.linky, x, y )
        self.addLink( source, dest, linktype=linkType )
        if linkType == 'data' and 'Switch' in stags and 'Switch' in dtags:
            # Routing uses each switch link's capacity and delay, so ask for them now (no silent defaults)
            self.askNewLinkValues( self.link, source[ 'text' ], dest[ 'text' ] )
        if linkType == 'control':
            controllerName = ''
            switchName = ''
            if 'Controller' in stags:
                controllerName = source[ 'text' ]
                switchName = dest[ 'text' ]
            else:
                controllerName = dest[ 'text' ]
                switchName = source[ 'text' ]

            self.switchOpts[switchName]['controllers'].append(controllerName)

        # We're done
        self.link = self.linkWidget = None

    # Menu handlers

    def about( self ):
        "Display about box."
        about = self.aboutBox
        if about is None:
            bg = Theme.surface
            about = Toplevel( bg=bg, padx=28, pady=22 )
            about.title( 'About' )
            about.resizable( False, False )
            try:
                about.transient( self.top )
            except TclError:
                pass
            desc = 'A simple network editor for Mininet'
            version = u'Version '+MINIEDIT_VERSION+u'  ·  Mininet '+VERSION
            author = 'Originally by Bob Lantz <rlantz@cs>, April 2010'
            enhancements = 'Enhancements by Gregory Gee, since July 2013'
            www = 'http://gregorygee.wordpress.com/category/miniedit/'
            Label( about, text=self.appName, font=Theme.font( 8, 'bold' ),
                   bg=bg, fg=Theme.text ).pack()
            Label( about, text=desc, font=Theme.font( 1 ), bg=bg,
                   fg=Theme.muted ).pack( pady=( 2, 4 ) )
            Label( about, text=version, font=Theme.font( -1, 'bold' ),
                   bg=Theme.accentSoft, fg=Theme.accent, padx=10,
                   pady=3 ).pack( pady=( 6, 14 ) )
            Label( about, text=author, font=Theme.font( -1 ), bg=bg,
                   fg=Theme.text ).pack( pady=2 )
            Label( about, text=enhancements, font=Theme.font( -1 ), bg=bg,
                   fg=Theme.text ).pack( pady=2 )
            line5 = Entry( about, font=Theme.font( -1 ), width=len(www),
                           justify=CENTER, highlightthickness=0, bd=0,
                           readonlybackground=bg, fg=Theme.accent )
            line5.insert(0, www)
            line5.configure(state='readonly')
            line5.pack( pady=( 10, 16 ) )
            def hide():
                about.withdraw()
            modernButton( about, 'Close', hide, kind='primary',
                          width=10 ).pack()
            self.aboutBox = about
            # Hide on close rather than destroying window
            Wm.wm_protocol( about, name='WM_DELETE_WINDOW', func=hide )
        # Show (existing) window
        about.deiconify()

    def createToolImages( self ):
        "Create toolbar (and icon) images."

    @staticmethod
    def checkIntf( intf ):
        "Make sure intf exists and is not configured."
        if ( ' %s:' % intf ) not in quietRun( 'ip link show' ):
            showerror(title="Error",
                      message='External interface ' +intf + ' does not exist! Skipping.')
            return False
        ips = re.findall( r'\d+\.\d+\.\d+\.\d+', quietRun( 'ifconfig ' + intf ) )
        if ips:
            showerror(title="Error",
                      message= intf + ' has an IP address and is probably in use! Skipping.' )
            return False
        return True

    def hostDetails( self, _ignore=None ):
        if ( self.selection is None or
             self.net is not None or
             self.selection not in self.itemToWidget ):
            return
        widget = self.itemToWidget[ self.selection ]
        name = widget[ 'text' ]
        tags = self.canvas.gettags( self.selection )
        if 'Host' not in tags:
            return

        prefDefaults = self.hostOpts[name]
        hostBox = HostDialog(self, title='Host Details', prefDefaults=prefDefaults)
        self.master.wait_window(hostBox.top)
        if hostBox.result:
            newHostOpts = {'nodeNum':self.hostOpts[name]['nodeNum']}
            newHostOpts['sched'] = hostBox.result['sched']
            if len(hostBox.result['startCommand']) > 0:
                newHostOpts['startCommand'] = hostBox.result['startCommand']
            if len(hostBox.result['stopCommand']) > 0:
                newHostOpts['stopCommand'] = hostBox.result['stopCommand']
            if len(hostBox.result['cpu']) > 0:
                newHostOpts['cpu'] = float(hostBox.result['cpu'])
            if len(hostBox.result['cores']) > 0:
                newHostOpts['cores'] = hostBox.result['cores']
            if len(hostBox.result['hostname']) > 0:
                newHostOpts['hostname'] = hostBox.result['hostname']
                self.renameRefs( widget[ 'text' ], hostBox.result['hostname'] )
                name = hostBox.result['hostname']
                widget[ 'text' ] = name
            if len(hostBox.result['defaultRoute']) > 0:
                newHostOpts['defaultRoute'] = hostBox.result['defaultRoute']
            if len(hostBox.result['ip']) > 0:
                newHostOpts['ip'] = hostBox.result['ip']
            if len(hostBox.result['externalInterfaces']) > 0:
                newHostOpts['externalInterfaces'] = hostBox.result['externalInterfaces']
            if len(hostBox.result['vlanInterfaces']) > 0:
                newHostOpts['vlanInterfaces'] = hostBox.result['vlanInterfaces']
            if len(hostBox.result['privateDirectory']) > 0:
                newHostOpts['privateDirectory'] = hostBox.result['privateDirectory']
            self.hostOpts[name] = newHostOpts
            info( 'New host details for ' + name + ' = ' + str(newHostOpts), '\n' )

    def switchDetails( self, _ignore=None ):
        if ( self.selection is None or
             self.net is not None or
             self.selection not in self.itemToWidget ):
            return
        widget = self.itemToWidget[ self.selection ]
        name = widget[ 'text' ]
        tags = self.canvas.gettags( self.selection )
        if 'Switch' not in tags:
            return

        prefDefaults = self.switchOpts[name]
        switchBox = SwitchDialog(self, title='Switch Details', prefDefaults=prefDefaults)
        self.master.wait_window(switchBox.top)
        if switchBox.result:
            newSwitchOpts = {'nodeNum':self.switchOpts[name]['nodeNum']}
            newSwitchOpts['switchType'] = switchBox.result['switchType']
            newSwitchOpts['controllers'] = self.switchOpts[name]['controllers']
            if len(switchBox.result['startCommand']) > 0:
                newSwitchOpts['startCommand'] = switchBox.result['startCommand']
            if len(switchBox.result['stopCommand']) > 0:
                newSwitchOpts['stopCommand'] = switchBox.result['stopCommand']
            if len(switchBox.result['dpctl']) > 0:
                newSwitchOpts['dpctl'] = switchBox.result['dpctl']
            if len(switchBox.result['dpid']) > 0:
                newSwitchOpts['dpid'] = switchBox.result['dpid']
            if len(switchBox.result['hostname']) > 0:
                newSwitchOpts['hostname'] = switchBox.result['hostname']
                self.renameRefs( widget[ 'text' ], switchBox.result['hostname'] )
                name = switchBox.result['hostname']
                widget[ 'text' ] = name
            if len(switchBox.result['externalInterfaces']) > 0:
                newSwitchOpts['externalInterfaces'] = switchBox.result['externalInterfaces']
            newSwitchOpts['switchIP'] = switchBox.result['switchIP']
            newSwitchOpts['sflow'] = switchBox.result['sflow']
            newSwitchOpts['netflow'] = switchBox.result['netflow']
            self.switchOpts[name] = newSwitchOpts
            info( 'New switch details for ' + name + ' = ' + str(newSwitchOpts), '\n' )

    def neighborNames( self, widget ):
        "Names of the nodes joined to widget by data links, in link order."
        names = []
        for other, link in widget.links.items():
            detail = self.links.get( link )
            if detail is not None and detail[ 'type' ] == 'data':
                names.append( other[ 'text' ] )
        return names

    def renameRefs( self, oldName, newName ):
        "Keep router/L2-switch per-link settings pointing at a renamed node."
        if oldName == newName:
            return
        for opts in self.switchOpts.values():
            for key in ( 'interfaces', 'ports' ):
                for entry in opts.get( key, [] ):
                    if entry and entry[ 0 ] == oldName:
                        entry[ 0 ] = newName

    def usableName( self, widget, requested ):
        "Return the requested node name if free, else the current one."
        current = widget[ 'text' ]
        if not requested or requested == current:
            return current
        for other in self.widgetToItem:
            if other is not widget and other[ 'text' ] == requested:
                showerror( title='Error',
                           message="A node named '%s' already exists." % requested )
                return current
        return requested

    def legacyRouterDetails( self, _ignore=None ):
        "Edit a router: interface addresses, static routes, forwarding."
        if ( self.selection is None or
             self.net is not None or
             self.selection not in self.itemToWidget ):
            return
        widget = self.itemToWidget[ self.selection ]
        name = widget[ 'text' ]
        tags = self.canvas.gettags( self.selection )
        if 'LegacyRouter' not in tags:
            return

        oldOpts = self.switchOpts[name]
        box = RouterDialog( self, title='Router Details', prefDefaults=oldOpts,
                            neighbors=self.neighborNames( widget ) )
        self.master.wait_window( box.top )
        if box.result:
            result = box.result
            newName = self.usableName( widget, result['hostname'] )
            newOpts = { 'nodeNum': oldOpts['nodeNum'],
                        'hostname': newName,
                        'switchType': 'legacyRouter',
                        'ipForward': result['ipForward'] }
            for key in ( 'startCommand', 'stopCommand', 'interfaces',
                         'routes', 'externalInterfaces' ):
                if len( result[ key ] ) > 0:
                    newOpts[ key ] = result[ key ]
            if newName != name:
                self.renameRefs( name, newName )
                widget[ 'text' ] = newName
                del self.switchOpts[ name ]
            self.switchOpts[ newName ] = newOpts
            info( 'New router details for ' + newName + ' = ' + str(newOpts), '\n' )

    def legacySwitchDetails( self, _ignore=None ):
        "Edit an L2 switch: management IP, STP, MAC aging, VLANs per port."
        if ( self.selection is None or
             self.net is not None or
             self.selection not in self.itemToWidget ):
            return
        widget = self.itemToWidget[ self.selection ]
        name = widget[ 'text' ]
        tags = self.canvas.gettags( self.selection )
        if 'LegacySwitch' not in tags:
            return

        oldOpts = self.switchOpts[name]
        box = LegacySwitchDialog( self, title='L2 Switch Details',
                                  prefDefaults=oldOpts,
                                  neighbors=self.neighborNames( widget ) )
        self.master.wait_window( box.top )
        if box.result:
            result = box.result
            newName = self.usableName( widget, result['hostname'] )
            newOpts = { 'nodeNum': oldOpts['nodeNum'],
                        'hostname': newName,
                        'switchType': 'legacySwitch',
                        'controllers': oldOpts.get( 'controllers', [] ),
                        'stp': result['stp'] }
            for key in ( 'startCommand', 'stopCommand', 'dpid', 'switchIP',
                         'macAging', 'ports', 'externalInterfaces' ):
                if len( result[ key ] ) > 0:
                    newOpts[ key ] = result[ key ]
            if newName != name:
                self.renameRefs( name, newName )
                widget[ 'text' ] = newName
                del self.switchOpts[ name ]
            self.switchOpts[ newName ] = newOpts
            info( 'New L2 switch details for ' + newName + ' = ' + str(newOpts), '\n' )

    def linkUp( self ):
        if ( self.selection is None or
             self.net is None):
            return
        link = self.selection
        linkDetail =  self.links[link]
        src = linkDetail['src']
        dst = linkDetail['dest']
        srcName, dstName = src[ 'text' ], dst[ 'text' ]
        self.net.configLinkStatus(srcName, dstName, 'up')
        self.canvas.itemconfig(link, dash=())
        self.downLinks.discard( link )
        self.refreshLinkLights()

    def linkDown( self ):
        if ( self.selection is None or
             self.net is None):
            return
        link = self.selection
        linkDetail =  self.links[link]
        src = linkDetail['src']
        dst = linkDetail['dest']
        srcName, dstName = src[ 'text' ], dst[ 'text' ]
        self.net.configLinkStatus(srcName, dstName, 'down')
        self.canvas.itemconfig(link, dash=(4, 4))
        self.downLinks.add( link )
        self.refreshLinkLights()

    def askNewLinkValues( self, link, a, b ):
        """Ask a new switch-to-switch link's bandwidth (Mbit) and delay (e.g. 5ms) until both are given or Cancel.
        Cancel leaves the link without values; saving then warns about it."""
        opts = {}
        while True:
            try:
                box = LinkDialog( self, title='New link %s - %s: enter Bandwidth and Delay' % ( a, b ),
                                  linkDefaults=opts )
            except ValueError:
                showerror( title='Not a number', message='Bandwidth must be a whole number of Mbit.',
                           parent=self.top )
                continue
            if box.result is None:
                return
            opts = box.result
            if 'bw' in opts and opts.get( 'delay' ):
                self.links[ link ][ 'linkOpts' ] = opts
                return
            showerror( title='Bandwidth and delay needed',
                       message='The routing controller uses both. Enter a bandwidth (Mbit) and a delay '
                               '(for example 5ms), or press Cancel.', parent=self.top )

    def linksProblem( self ):
        "Switch-to-switch links without a bandwidth or delay (the dashboard would have to guess them)."
        bad = []
        for d in self.links.values():
            if d[ 'type' ] != 'data':
                continue
            st = self.canvas.gettags( self.widgetToItem[ d[ 'src' ] ] )
            dt = self.canvas.gettags( self.widgetToItem[ d[ 'dest' ] ] )
            o = d.get( 'linkOpts' ) or {}
            if 'Switch' in st and 'Switch' in dt and ( 'bw' not in o or not o.get( 'delay' ) ):
                bad.append( '%s-%s' % ( d[ 'src' ][ 'text' ], d[ 'dest' ][ 'text' ] ) )
        return bad

    def linkDetails( self, _ignore=None ):
        if ( self.selection is None or
             self.net is not None):
            return
        link = self.selection

        linkDetail =  self.links[link]
        # src = linkDetail['src']
        # dest = linkDetail['dest']
        linkopts = linkDetail['linkOpts']
        linkBox = LinkDialog(self, title='Link Details', linkDefaults=linkopts)
        if linkBox.result is not None:
            linkDetail['linkOpts'] = linkBox.result
            info( 'New link details = ' + str(linkBox.result), '\n' )

    def prefDetails( self ):
        prefDefaults = self.appPrefs
        prefBox = PrefsDialog(self, title='Preferences', prefDefaults=prefDefaults)
        info( 'New Prefs = ' + str(prefBox.result), '\n' )
        if prefBox.result:
            self.appPrefs = prefBox.result


    def controllerDetails( self ):
        if ( self.selection is None or
             self.net is not None or
             self.selection not in self.itemToWidget ):
            return
        widget = self.itemToWidget[ self.selection ]
        name = widget[ 'text' ]
        tags = self.canvas.gettags( self.selection )
        oldName = name
        if 'Controller' not in tags:
            return

        ctrlrBox = ControllerDialog(self, title='Controller Details', ctrlrDefaults=self.controllers[name])
        if ctrlrBox.result:
            # debug( 'Controller is ' + ctrlrBox.result[0], '\n' )
            if len(ctrlrBox.result['hostname']) > 0:
                name = ctrlrBox.result['hostname']
                widget[ 'text' ] = name
            else:
                ctrlrBox.result['hostname'] = name
            self.controllers[name] = ctrlrBox.result
            info( 'New controller details for ' + name + ' = ' + str(self.controllers[name]), '\n' )
            # Find references to controller and change name
            if oldName != name:
                for widget, item in self.widgetToItem.items():
                    switchName = widget[ 'text' ]
                    tags = self.canvas.gettags( item )
                    if 'Switch' in tags:
                        switch = self.switchOpts[switchName]
                        if oldName in switch['controllers']:
                            switch['controllers'].remove(oldName)
                            switch['controllers'].append(name)


    def listBridge( self, _ignore=None ):
        if ( self.selection is None or
             self.net is None or
             self.selection not in self.itemToWidget ):
            return
        name = self.itemToWidget[ self.selection ][ 'text' ]
        tags = self.canvas.gettags( self.selection )

        if name not in self.net.nameToNode:
            return
        if 'Switch' in tags or 'LegacySwitch' in tags:
            call(["xterm -T 'Bridge Details' -sb -sl 2000 -e 'ovs-vsctl list bridge " + name + "; read -p \"Press Enter to close\"' &"], shell=True)

    @staticmethod
    def ovsShow( _ignore=None ):
        call(["xterm -T 'OVS Summary' -sb -sl 2000 -e 'ovs-vsctl show; read -p \"Press Enter to close\"' &"], shell=True)

    @staticmethod
    def rootTerminal( _ignore=None ):
        call(["xterm -T 'Root Terminal' -sb -sl 2000 &"], shell=True)

    # Model interface
    #
    # Ultimately we will either want to use a topo or
    # mininet object here, probably.

    def addLink( self, source, dest, linktype='data', linkopts=None ):
        "Add link to model."
        if linkopts is None:
            linkopts = {}
        source.links[ dest ] = self.link
        dest.links[ source ] = self.link
        self.links[ self.link ] = {'type':linktype,
                                   'src':source,
                                   'dest':dest,
                                   'linkOpts':linkopts}
        self.makeLinkLights( self.link )

    def deleteLink( self, link ):
        "Delete link from model."
        pair = self.links.get( link, None )
        if pair is not None:
            source=pair['src']
            dest=pair['dest']
            del source.links[ dest ]
            del dest.links[ source ]
            stags = self.canvas.gettags( self.widgetToItem[ source ] )
            # dtags = self.canvas.gettags( self.widgetToItem[ dest ] )
            ltags = self.canvas.gettags( link )

            if 'control' in ltags:
                controllerName = ''
                switchName = ''
                if 'Controller' in stags:
                    controllerName = source[ 'text' ]
                    switchName = dest[ 'text' ]
                else:
                    controllerName = dest[ 'text' ]
                    switchName = source[ 'text' ]

                if controllerName in self.switchOpts[switchName]['controllers']:
                    self.switchOpts[switchName]['controllers'].remove(controllerName)


        if link is not None:
            self.canvas.delete( 'light%d' % link )
            self.downLinks.discard( link )
            del self.links[ link ]

    def deleteNode( self, item ):
        "Delete node (and its links) from model."

        widget = self.itemToWidget[ item ]
        tags = self.canvas.gettags(item)
        if 'Controller' in tags:
            # remove from switch controller lists
            for searchwidget, searchitem in self.widgetToItem.items():
                name = searchwidget[ 'text' ]
                tags = self.canvas.gettags( searchitem )
                if 'Switch' in tags:
                    if widget['text'] in self.switchOpts[name]['controllers']:
                        self.switchOpts[name]['controllers'].remove(widget['text'])
        for link in tuple( widget.links.values() ):
            # Delete from view and model
            self.deleteItem( link )
        del self.itemToWidget[ item ]
        del self.widgetToItem[ widget ]

    def buildNodes( self, net):
        # Make nodes
        info( "Getting Hosts and Switches.\n" )
        for widget, item in self.widgetToItem.items():
            name = widget[ 'text' ]
            tags = self.canvas.gettags( item )
            # debug( name+' has '+str(tags), '\n' )

            if 'Switch' in tags:
                opts = self.switchOpts[name]
                # debug( str(opts), '\n' )

                # Create the correct switch class
                switchClass = customOvs
                switchParms={}
                if 'dpctl' in opts:
                    switchParms['listenPort']=int(opts['dpctl'])
                if 'dpid' in opts:
                    switchParms['dpid']=opts['dpid']
                if opts['switchType'] == 'default':
                    if self.appPrefs['switchType'] == 'ivs':
                        switchClass = IVSSwitch
                    elif self.appPrefs['switchType'] == 'user':
                        switchClass = CustomUserSwitch
                    elif self.appPrefs['switchType'] == 'userns':
                        switchParms['inNamespace'] = True
                        switchClass = CustomUserSwitch
                    else:
                        switchClass = customOvs
                elif opts['switchType'] == 'user':
                    switchClass = CustomUserSwitch
                elif opts['switchType'] == 'userns':
                    switchClass = CustomUserSwitch
                    switchParms['inNamespace'] = True
                elif opts['switchType'] == 'ivs':
                    switchClass = IVSSwitch
                else:
                    switchClass = customOvs

                if switchClass == customOvs:
                    # Set OpenFlow versions
                    self.openFlowVersions = []
                    if self.appPrefs['openFlowVersions']['ovsOf10'] == '1':
                        self.openFlowVersions.append('OpenFlow10')
                    if self.appPrefs['openFlowVersions']['ovsOf11'] == '1':
                        self.openFlowVersions.append('OpenFlow11')
                    if self.appPrefs['openFlowVersions']['ovsOf12'] == '1':
                        self.openFlowVersions.append('OpenFlow12')
                    if self.appPrefs['openFlowVersions']['ovsOf13'] == '1':
                        self.openFlowVersions.append('OpenFlow13')
                    protoList = ",".join(self.openFlowVersions)
                    switchParms['protocols'] = protoList
                newSwitch = net.addSwitch( name , cls=switchClass, **switchParms)

                # Some post startup config
                if switchClass == CustomUserSwitch:
                    if 'switchIP' in opts:
                        if len(opts['switchIP']) > 0:
                            newSwitch.setSwitchIP(opts['switchIP'])
                if switchClass == customOvs:
                    if 'switchIP' in opts:
                        if len(opts['switchIP']) > 0:
                            newSwitch.setSwitchIP(opts['switchIP'])

                # Attach external interfaces
                if 'externalInterfaces' in opts:
                    for extInterface in opts['externalInterfaces']:
                        if self.checkIntf(extInterface):
                            Intf( extInterface, node=newSwitch )

            elif 'LegacySwitch' in tags:
                opts = self.switchOpts[name]
                switchParms = {}
                if 'dpid' in opts:
                    switchParms['dpid'] = opts['dpid']
                newSwitch = net.addSwitch( name , cls=LegacySwitch, **switchParms)
                if len(opts.get('switchIP', '')) > 0:
                    newSwitch.setSwitchIP(opts['switchIP'])
                # Attach external interfaces
                for extInterface in opts.get('externalInterfaces', []):
                    if self.checkIntf(extInterface):
                        Intf( extInterface, node=newSwitch )
            elif 'LegacyRouter' in tags:
                opts = self.switchOpts[name]
                newSwitch = net.addHost( name , cls=LegacyRouter)
                # Attach external interfaces
                for extInterface in opts.get('externalInterfaces', []):
                    if self.checkIntf(extInterface):
                        Intf( extInterface, node=newSwitch )
            elif 'Host' in tags:
                opts = self.hostOpts[name]
                # debug( str(opts), '\n' )
                ip = None
                defaultRoute = None
                if 'defaultRoute' in opts and len(opts['defaultRoute']) > 0:
                    defaultRoute = 'via '+opts['defaultRoute']
                if 'ip' in opts and len(opts['ip']) > 0:
                    ip = opts['ip']
                else:
                    nodeNum = self.hostOpts[name]['nodeNum']
                    ipBaseNum, prefixLen = netParse( self.appPrefs['ipBase'] )
                    ip = ipAdd(i=nodeNum, prefixLen=prefixLen, ipBaseNum=ipBaseNum)

                # Create the correct host class
                if 'cores' in opts or 'cpu' in opts:
                    if 'privateDirectory' in opts:
                        hostCls = partial( CPULimitedHost,
                                           privateDirs=opts['privateDirectory'] )
                    else:
                        hostCls=CPULimitedHost
                else:
                    if 'privateDirectory' in opts:
                        hostCls = partial( Host,
                                           privateDirs=opts['privateDirectory'] )
                    else:
                        hostCls=Host
                debug( hostCls, '\n' )
                newHost = net.addHost( name,
                                       cls=hostCls,
                                       ip=ip,
                                       defaultRoute=defaultRoute
                                      )

                # Set the CPULimitedHost specific options
                if 'cores' in opts:
                    newHost.setCPUs(cores = opts['cores'])
                if 'cpu' in opts:
                    newHost.setCPUFrac(f=opts['cpu'], sched=opts['sched'])

                # Attach external interfaces
                if 'externalInterfaces' in opts:
                    for extInterface in opts['externalInterfaces']:
                        if self.checkIntf(extInterface):
                            Intf( extInterface, node=newHost )
                if 'vlanInterfaces' in opts:
                    if len(opts['vlanInterfaces']) > 0:
                        info( 'Checking that OS is VLAN prepared\n' )
                        self.pathCheck('vconfig', moduleName='vlan package')
                        moduleDeps( add='8021q' )
            elif 'Controller' in tags:
                opts = self.controllers[name]

                # Get controller info from panel
                controllerType = opts['controllerType']
                if 'controllerProtocol' in opts:
                    controllerProtocol = opts['controllerProtocol']
                else:
                    controllerProtocol = 'tcp'
                    opts['controllerProtocol'] = 'tcp'
                controllerIP = opts['remoteIP']
                controllerPort = opts['remotePort']

                # Make controller
                info( 'Getting controller selection:'+controllerType, '\n' )
                if controllerType == 'remote':
                    net.addController(name=name,
                                      controller=RemoteController,
                                      ip=controllerIP,
                                      protocol=controllerProtocol,
                                      port=controllerPort)
                elif controllerType == 'inband':
                    net.addController(name=name,
                                      controller=InbandController,
                                      ip=controllerIP,
                                      protocol=controllerProtocol,
                                      port=controllerPort)
                elif controllerType == 'ovsc':
                    net.addController(name=name,
                                      controller=OVSController,
                                      protocol=controllerProtocol,
                                      port=controllerPort)
                else:
                    net.addController(name=name,
                                      controller=Controller,
                                      protocol=controllerProtocol,
                                      port=controllerPort)

            else:
                raise Exception( "Cannot create mystery node: " + name )

    @staticmethod
    def pathCheck( *args, **kwargs ):
        "Make sure each program in *args can be found in $PATH."
        moduleName = kwargs.get( 'moduleName', 'it' )
        for arg in args:
            if not quietRun( 'which ' + arg ):
                showerror(title="Error",
                      message= 'Cannot find required executable %s.\n' % arg +
                       'Please make sure that %s is installed ' % moduleName +
                       'and available in your $PATH.' )

    def buildLinks( self, net):
        # Make links
        info( "Getting Links.\n" )
        for key,link in self.links.items():
            tags = self.canvas.gettags(key)
            if 'data' in tags:
                src=link['src']
                dst=link['dest']
                linkopts=link['linkOpts']
                srcName, dstName = src[ 'text' ], dst[ 'text' ]
                srcNode, dstNode = net.nameToNode[ srcName ], net.nameToNode[ dstName ]
                if linkopts:
                    net.addLink(srcNode, dstNode, cls=TCLink, **linkopts)
                else:
                    # debug( str(srcNode) )
                    # debug( str(dstNode), '\n' )
                    net.addLink(srcNode, dstNode)
                self.canvas.itemconfig(key, dash=())


    def build( self ):
        "Build network based on our topology."

        dpctl = None
        if len(self.appPrefs['dpctl']) > 0:
            dpctl = int(self.appPrefs['dpctl'])
        net = Mininet( topo=None,
                       listenPort=dpctl,
                       build=False,
                       ipBase=self.appPrefs['ipBase'] )

        self.buildNodes(net)
        self.buildLinks(net)

        # Build network (we have to do this separately at the moment )
        net.build()

        return net


    def postStartSetup( self ):

        # Setup host details
        for widget, item in self.widgetToItem.items():
            name = widget[ 'text' ]
            tags = self.canvas.gettags( item )
            if 'Host' in tags:
                newHost = self.net.get(name)
                opts = self.hostOpts[name]
                # Attach vlan interfaces
                if 'vlanInterfaces' in opts:
                    for vlanInterface in opts['vlanInterfaces']:
                        info( 'adding vlan interface '+vlanInterface[1], '\n' )
                        newHost.cmdPrint('ifconfig '+name+'-eth0.'+vlanInterface[1]+' '+vlanInterface[0])
                # Run User Defined Start Command
                if 'startCommand' in opts:
                    newHost.cmdPrint(opts['startCommand'])
            if 'Switch' in tags:
                newNode = self.net.get(name)
                opts = self.switchOpts[name]
                # Run User Defined Start Command
                if 'startCommand' in opts:
                    newNode.cmdPrint(opts['startCommand'])
            if 'LegacyRouter' in tags:
                self.configureLegacyRouter( widget, self.net.get(name), self.switchOpts[name] )
            if 'LegacySwitch' in tags:
                self.configureLegacySwitch( widget, self.net.get(name), self.switchOpts[name] )


        # Configure NetFlow
        nflowValues = self.appPrefs['netflow']
        if len(nflowValues['nflowTarget']) > 0:
            nflowEnabled = False
            nflowSwitches = ''
            for widget, item in self.widgetToItem.items():
                name = widget[ 'text' ]
                tags = self.canvas.gettags( item )

                if 'Switch' in tags:
                    opts = self.switchOpts[name]
                    if 'netflow' in opts:
                        if opts['netflow'] == '1':
                            info( name+' has Netflow enabled\n' )
                            nflowSwitches = nflowSwitches+' -- set Bridge '+name+' netflow=@MiniEditNF'
                            nflowEnabled=True
            if nflowEnabled:
                nflowCmd = 'ovs-vsctl -- --id=@MiniEditNF create NetFlow '+ 'target=\\\"'+nflowValues['nflowTarget']+'\\\" '+ 'active-timeout='+nflowValues['nflowTimeout']
                if nflowValues['nflowAddId'] == '1':
                    nflowCmd = nflowCmd + ' add_id_to_interface=true'
                else:
                    nflowCmd = nflowCmd + ' add_id_to_interface=false'
                info( 'cmd = '+nflowCmd+nflowSwitches, '\n' )
                call(nflowCmd+nflowSwitches, shell=True)

            else:
                info( 'No switches with Netflow\n' )
        else:
            info( 'No NetFlow targets specified.\n' )

        # Configure sFlow
        sflowValues = self.appPrefs['sflow']
        if len(sflowValues['sflowTarget']) > 0:
            sflowEnabled = False
            sflowSwitches = ''
            for widget, item in self.widgetToItem.items():
                name = widget[ 'text' ]
                tags = self.canvas.gettags( item )

                if 'Switch' in tags:
                    opts = self.switchOpts[name]
                    if 'sflow' in opts:
                        if opts['sflow'] == '1':
                            info( name+' has sflow enabled\n' )
                            sflowSwitches = sflowSwitches+' -- set Bridge '+name+' sflow=@MiniEditSF'
                            sflowEnabled=True
            if sflowEnabled:
                sflowCmd = 'ovs-vsctl -- --id=@MiniEditSF create sFlow '+ 'target=\\\"'+sflowValues['sflowTarget']+'\\\" '+ 'header='+sflowValues['sflowHeader']+' '+ 'sampling='+sflowValues['sflowSampling']+' '+ 'polling='+sflowValues['sflowPolling']
                info( 'cmd = '+sflowCmd+sflowSwitches, '\n' )
                call(sflowCmd+sflowSwitches, shell=True)

            else:
                info( 'No switches with sflow\n' )
        else:
            info( 'No sFlow targets specified.\n' )

        ## NOTE: MAKE SURE THIS IS LAST THING CALLED
        # Start the CLI if enabled
        if self.appPrefs['startCLI'] == '1':
            info( "\n\n NOTE: PLEASE REMEMBER TO EXIT THE CLI BEFORE YOU PRESS THE STOP BUTTON. Not exiting will prevent MiniEdit from quitting and will prevent you from starting the network again during this session.\n\n")
            CLI(self.net)

    def portTo( self, node, neighborName ):
        "Name of node's interface facing neighborName, or None."
        other = self.net.nameToNode.get( neighborName )
        if other is None:
            return None
        conns = node.connectionsTo( other )
        if not conns:
            return None
        return conns[ 0 ][ 0 ]

    def configureLegacyRouter( self, widget, node, opts ):
        "Apply router settings once the network is up."
        if opts.get( 'ipForward' ) == '0':
            info( node.name + ': IP forwarding disabled\n' )
            node.cmd( 'sysctl -w net.ipv4.ip_forward=0' )
        for neighbor, ip in opts.get( 'interfaces', [] ):
            intf = self.portTo( node, neighbor )
            if intf is None:
                warn( node.name + ' is no longer linked to ' + neighbor +
                      '; skipping ' + ip + '\n' )
                continue
            info( node.name + ': ' + intf.name + ' (to ' + neighbor + ') = ' + ip + '\n' )
            intf.setIP( ip )
        for network, via in opts.get( 'routes', [] ):
            node.cmdPrint( 'ip route add ' + network + ' via ' + via )
        if 'startCommand' in opts:
            node.cmdPrint( opts['startCommand'] )

    def configureLegacySwitch( self, widget, node, opts ):
        "Apply L2 switch settings once the network is up."
        if opts.get( 'stp' ) == '1':
            info( node.name + ': spanning tree enabled\n' )
            call( [ 'ovs-vsctl', 'set', 'bridge', node.name, 'stp_enable=true' ] )
        if len( opts.get( 'macAging', '' ) ) > 0:
            call( [ 'ovs-vsctl', 'set', 'bridge', node.name,
                    'other_config:mac-aging-time=' + opts['macAging'] ] )
        for neighbor, vlans in opts.get( 'ports', [] ):
            intf = self.portTo( node, neighbor )
            if intf is None:
                warn( node.name + ' is no longer linked to ' + neighbor +
                      '; skipping VLANs ' + vlans + '\n' )
                continue
            ids = [ v for v in vlans.split( ',' ) if v ]
            if len( ids ) == 1:
                info( node.name + ': ' + intf.name + ' access VLAN ' + ids[ 0 ] + '\n' )
                call( [ 'ovs-vsctl', 'set', 'port', intf.name, 'tag=' + ids[ 0 ] ] )
            elif ids:
                info( node.name + ': ' + intf.name + ' trunk VLANs ' + vlans + '\n' )
                call( [ 'ovs-vsctl', 'set', 'port', intf.name,
                        'trunks=' + ','.join( ids ) ] )
        if 'startCommand' in opts:
            node.cmdPrint( opts['startCommand'] )

    def legacyRouterScript( self, widget ):
        "Lines of exported-script code that configure a router."
        name = widget[ 'text' ]
        opts = self.switchOpts[name]
        live = self.neighborNames( widget )
        lines = []
        for neighbor, ip in opts.get( 'interfaces', [] ):
            if neighbor in live:
                lines.append( "%s.connectionsTo(%s)[0][0].setIP('%s')" % ( name, neighbor, ip ) )
        for network, via in opts.get( 'routes', [] ):
            lines.append( "%s.cmdPrint('ip route add %s via %s')" % ( name, network, via ) )
        if 'startCommand' in opts:
            lines.append( "%s.cmdPrint('%s')" % ( name, opts['startCommand'] ) )
        return lines

    def legacySwitchScript( self, widget ):
        "Lines of exported-script code that configure an L2 switch."
        name = widget[ 'text' ]
        opts = self.switchOpts[name]
        live = self.neighborNames( widget )
        lines = []
        if len( opts.get( 'switchIP', '' ) ) > 0:
            lines.append( "%s.cmd('ifconfig %s %s')" % ( name, name, opts['switchIP'] ) )
        if opts.get( 'stp' ) == '1':
            lines.append( "call(['ovs-vsctl', 'set', 'bridge', '%s', 'stp_enable=true'])" % name )
        if len( opts.get( 'macAging', '' ) ) > 0:
            lines.append( "call(['ovs-vsctl', 'set', 'bridge', '%s', 'other_config:mac-aging-time=%s'])"
                          % ( name, opts['macAging'] ) )
        for neighbor, vlans in opts.get( 'ports', [] ):
            if neighbor not in live:
                continue
            ids = [ v for v in vlans.split( ',' ) if v ]
            port = "%s.connectionsTo(%s)[0][0].name" % ( name, neighbor )
            if len( ids ) == 1:
                lines.append( "call(['ovs-vsctl', 'set', 'port', %s, 'tag=%s'])" % ( port, ids[ 0 ] ) )
            elif ids:
                lines.append( "call(['ovs-vsctl', 'set', 'port', %s, 'trunks=%s'])"
                              % ( port, ','.join( ids ) ) )
        if 'startCommand' in opts:
            lines.append( "%s.cmdPrint('%s')" % ( name, opts['startCommand'] ) )
        return lines

    def start( self ):
        "Start network."
        if self.net is None:
            self.net = self.build()

            # Since I am going to inject per switch controllers.
            # I can't call net.start().  I have to replicate what it
            # does and add the controller options.
            #self.net.start()
            info( '**** Starting %s controllers\n' % len( self.net.controllers ) )
            for controller in self.net.controllers:
                info( str(controller) + ' ')
                controller.start()
            info('\n')
            info( '**** Starting %s switches\n' % len( self.net.switches ) )
            #for switch in self.net.switches:
            #    info( switch.name + ' ')
            #    switch.start( self.net.controllers )
            for widget, item in self.widgetToItem.items():
                name = widget[ 'text' ]
                tags = self.canvas.gettags( item )
                if 'Switch' in tags:
                    opts = self.switchOpts[name]
                    switchControllers = []
                    for ctrl in opts['controllers']:
                        switchControllers.append(self.net.get(ctrl))
                    info( name + ' ')
                    # Figure out what controllers will manage this switch
                    self.net.get(name).start( switchControllers )
                if 'LegacySwitch' in tags:
                    self.net.get(name).start( [] )
                    info( name + ' ')
            info('\n')

            self.postStartSetup()

    def stop( self ):
        "Stop network."
        if self.net is not None:
            # Stop host details
            for widget, item in self.widgetToItem.items():
                name = widget[ 'text' ]
                tags = self.canvas.gettags( item )
                if 'Host' in tags:
                    newHost = self.net.get(name)
                    opts = self.hostOpts[name]
                    # Run User Defined Stop Command
                    if 'stopCommand' in opts:
                        newHost.cmdPrint(opts['stopCommand'])
                if 'Switch' in tags:
                    newNode = self.net.get(name)
                    opts = self.switchOpts[name]
                    # Run User Defined Stop Command
                    if 'stopCommand' in opts:
                        newNode.cmdPrint(opts['stopCommand'])
                if 'LegacyRouter' in tags or 'LegacySwitch' in tags:
                    newNode = self.net.get(name)
                    opts = self.switchOpts[name]
                    # Run User Defined Stop Command
                    if 'stopCommand' in opts:
                        newNode.cmdPrint(opts['stopCommand'])

            self.net.stop()
        cleanUpScreens()
        self.net = None

    def do_linkPopup(self, event):
        # display the popup menu
        if self.net is None:
            try:
                self.linkPopup.tk_popup(event.x_root, event.y_root, 0)
            finally:
                # make sure to release the grab (Tk 8.0a1 only)
                self.linkPopup.grab_release()
        else:
            try:
                self.linkRunPopup.tk_popup(event.x_root, event.y_root, 0)
            finally:
                # make sure to release the grab (Tk 8.0a1 only)
                self.linkRunPopup.grab_release()

    def do_controllerPopup(self, event):
        # display the popup menu
        if self.net is None:
            try:
                self.controllerPopup.tk_popup(event.x_root, event.y_root, 0)
            finally:
                # make sure to release the grab (Tk 8.0a1 only)
                self.controllerPopup.grab_release()

    def do_legacyRouterPopup(self, event):
        # display the popup menu
        if self.net is None:
            popup = self.legacyRouterPopup
        else:
            popup = self.legacyRouterRunPopup
        try:
            popup.tk_popup(event.x_root, event.y_root, 0)
        finally:
            # make sure to release the grab (Tk 8.0a1 only)
            popup.grab_release()

    def do_hostPopup(self, event):
        # display the popup menu
        if self.net is None:
            try:
                self.hostPopup.tk_popup(event.x_root, event.y_root, 0)
            finally:
                # make sure to release the grab (Tk 8.0a1 only)
                self.hostPopup.grab_release()
        else:
            try:
                self.hostRunPopup.tk_popup(event.x_root, event.y_root, 0)
            finally:
                # make sure to release the grab (Tk 8.0a1 only)
                self.hostRunPopup.grab_release()

    def do_legacySwitchPopup(self, event):
        # display the popup menu
        if self.net is None:
            popup = self.legacySwitchPopup
        else:
            popup = self.switchRunPopup
        try:
            popup.tk_popup(event.x_root, event.y_root, 0)
        finally:
            # make sure to release the grab (Tk 8.0a1 only)
            popup.grab_release()

    def do_switchPopup(self, event):
        # display the popup menu
        if self.net is None:
            try:
                self.switchPopup.tk_popup(event.x_root, event.y_root, 0)
            finally:
                # make sure to release the grab (Tk 8.0a1 only)
                self.switchPopup.grab_release()
        else:
            try:
                self.switchRunPopup.tk_popup(event.x_root, event.y_root, 0)
            finally:
                # make sure to release the grab (Tk 8.0a1 only)
                self.switchRunPopup.grab_release()

    def xterm( self, _ignore=None ):
        "Make an xterm when a button is pressed."
        if ( self.selection is None or
             self.net is None or
             self.selection not in self.itemToWidget ):
            return
        name = self.itemToWidget[ self.selection ][ 'text' ]
        if name not in self.net.nameToNode:
            return
        term = makeTerm( self.net.nameToNode[ name ], 'Host', term=self.appPrefs['terminalType'] )
        self.net.terms.append(term)

    def iperf( self, _ignore=None ):
        "Make an xterm when a button is pressed."
        if ( self.selection is None or
             self.net is None or
             self.selection not in self.itemToWidget ):
            return
        name = self.itemToWidget[ self.selection ][ 'text' ]
        if name not in self.net.nameToNode:
            return
        self.net.nameToNode[ name ].cmd( 'iperf -s -p 5001 &' )

    ### BELOW HERE IS THE TOPOLOGY IMPORT CODE ###

    def parseArgs( self ):
        """Parse command-line args and return options object.
           returns: opts parse options dict"""

        if '--custom' in sys.argv:
            index = sys.argv.index( '--custom' )
            if len( sys.argv ) > index + 1:
                filename = sys.argv[ index + 1 ]
                self.parseCustomFile( filename )
            else:
                raise Exception( 'Custom file name not found' )

        desc = ( "The %prog utility creates Mininet network from the\n"
                 "command line. It can create parametrized topologies,\n"
                 "invoke the Mininet CLI, and run tests." )

        usage = ( '%prog [options]\n'
                  '(type %prog -h for details)' )

        opts = OptionParser( description=desc, usage=usage )

        addDictOption( opts, TOPOS, TOPODEF, 'topo' )
        addDictOption( opts, LINKS, LINKDEF, 'link' )

        opts.add_option( '--custom', type='string', default=None,
                         help='read custom topo and node params from .py ' +
                         'file' )
        opts.add_option( '--open', type='string', default=None,
                         help='open this .mn topology at startup' )
        opts.add_option( '--unsaved-name', type='string', default=None,
                         dest='unsaved_name',
                         help='with --open: treat it as a new, unsaved '
                         'topology and suggest NAME.mn when saving' )

        self.options, self.args = opts.parse_args()
        # We don't accept extra arguments after the options
        if self.args:
            opts.print_help()
            exit()

    def setCustom( self, name, value ):
        "Set custom parameters for MininetRunner."
        if name in ( 'topos', 'switches', 'hosts', 'controllers' ):
            # Update dictionaries
            param = name.upper()
            globals()[ param ].update( value )
        elif name == 'validate':
            # Add custom validate function
            self.validate = value
        else:
            # Add or modify global variable or class
            globals()[ name ] = value

    def parseCustomFile( self, fileName ):
        "Parse custom file and add params before parsing cmd-line options."
        customs = {}
        if os.path.isfile( fileName ):
            with open( fileName, 'r' ) as f:
                exec( f.read() )  # pylint: disable=exec-used
            for name, val in customs.items():
                self.setCustom( name, val )
        else:
            raise Exception( 'could not find custom file: %s' % fileName )

    def importTopo( self ):
        info( 'topo='+self.options.topo, '\n' )
        if self.options.topo == 'none':
            return
        self.newTopology()
        topo = buildTopo( TOPOS, self.options.topo )
        link = customClass( LINKS, self.options.link )
        importNet = Mininet(topo=topo, build=False, link=link)
        importNet.build()

        c = self.canvas
        rowIncrement = 100
        currentY = 100

        # Add Controllers
        info( 'controllers:'+str(len(importNet.controllers)), '\n' )
        for controller in importNet.controllers:
            name = controller.name
            x = self.controllerCount*100+100
            self.addNode('Controller', self.controllerCount,
                 float(x), float(currentY), name=name)
            icon = self.findWidgetByName(name)
            icon.bind('<Button-3>', self.do_controllerPopup )
            ctrlr = { 'controllerType': 'ref',
                      'hostname': name,
                      'controllerProtocol': controller.protocol,
                      'remoteIP': controller.ip,
                      'remotePort': controller.port}
            self.controllers[name] = ctrlr



        currentY = currentY + rowIncrement

        # Add switches
        info( 'switches:'+str(len(importNet.switches)), '\n' )
        columnCount = 0
        for switch in importNet.switches:
            name = switch.name
            self.switchOpts[name] = {}
            self.switchOpts[name]['nodeNum']=self.switchCount
            self.switchOpts[name]['hostname']=name
            self.switchOpts[name]['switchType']='default'
            self.switchOpts[name]['controllers']=[]

            x = columnCount*100+100
            self.addNode('Switch', self.switchCount,
                 float(x), float(currentY), name=name)
            icon = self.findWidgetByName(name)
            icon.bind('<Button-3>', self.do_switchPopup )
            # Now link to controllers
            for controller in importNet.controllers:
                self.switchOpts[name]['controllers'].append(controller.name)
                dest = self.findWidgetByName(controller.name)
                dx, dy = c.coords( self.widgetToItem[ dest ] )
                self.link = c.create_line(float(x),
                                          float(currentY),
                                          dx,
                                          dy,
                                          width=4,
                                          fill='red',
                                          dash=(6, 4, 2, 4),
                                          tag='link' )
                c.itemconfig(self.link, tags=c.gettags(self.link)+('control',))
                self.addLink( icon, dest, linktype='control' )
                self.createControlLinkBindings()
                self.link = self.linkWidget = None
            if columnCount == 9:
                columnCount = 0
                currentY = currentY + rowIncrement
            else:
                columnCount =columnCount+1


        currentY = currentY + rowIncrement
        # Add hosts
        info( 'hosts:'+str(len(importNet.hosts)), '\n' )
        columnCount = 0
        for host in importNet.hosts:
            name = host.name
            self.hostOpts[name] = {'sched':'host'}
            self.hostOpts[name]['nodeNum']=self.hostCount
            self.hostOpts[name]['hostname']=name
            self.hostOpts[name]['ip']=host.IP()

            x = columnCount*100+100
            self.addNode('Host', self.hostCount,
                 float(x), float(currentY), name=name)
            icon = self.findWidgetByName(name)
            icon.bind('<Button-3>', self.do_hostPopup )
            if columnCount == 9:
                columnCount = 0
                currentY = currentY + rowIncrement
            else:
                columnCount =columnCount+1

        info( 'links:'+str(len(topo.links())), '\n' )
        #[('h1', 's3'), ('h2', 's4'), ('s3', 's4')]
        for link in topo.links():
            info( str(link), '\n' )
            srcNode = link[0]
            src = self.findWidgetByName(srcNode)
            sx, sy = self.canvas.coords( self.widgetToItem[ src ] )

            destNode = link[1]
            dest = self.findWidgetByName(destNode)
            dx, dy = self.canvas.coords( self.widgetToItem[ dest]  )

            params = topo.linkInfo( srcNode, destNode )
            info( 'Link Parameters='+str(params), '\n' )

            self.link = self.canvas.create_line( sx, sy, dx, dy, width=4,
                                             fill='blue', tag='link' )
            c.itemconfig(self.link, tags=c.gettags(self.link)+('data',))
            self.addLink( src, dest, linkopts=params )
            self.createDataLinkBindings()
            self.link = self.linkWidget = None

        importNet.stop()

def miniEditImages():
    "Create and return images for MiniEdit."

    # Image data. Git will be unhappy. However, the alternative
    # is to keep track of separate binary files, which is also
    # unappealing.

    return {
        'Select': BitmapImage(
            file='/usr/include/X11/bitmaps/left_ptr' ),

        'Switch': PhotoImage( data=r"""
R0lGODlhLgAgAPcAAB2ZxGq61imex4zH3RWWwmK41tzd3vn9/jCiyfX7/Q6SwFay0gBlmtnZ2snJ
yr+2tAuMu6rY6D6kyfHx8XO/2Uqszjmly6DU5uXz+JLN4uz3+kSrzlKx0ZeZm2K21BuYw67a6QB9
r+Xl5rW2uHW61On1+UGpzbrf6xiXwny9166vsMLCwgBdlAmHt8TFxgBwpNTs9C2hyO7t7ZnR5L/B
w0yv0NXV1gBimKGjpABtoQBuoqKkpiaUvqWmqHbB2/j4+Pf39729vgB/sN7w9obH3hSMugCAsonJ
4M/q8wBglgB6rCCaxLO0tX7C2wBqniGMuABzpuPl5f3+/v39/fr6+r7i7vP6/ABonV621LLc6zWk
yrq6uq6wskGlyUaszp6gohmYw8HDxKaoqn3E3LGztWGuzcnLzKmrrOnp6gB1qCaex1q001ewz+Dg
4QB3qrCxstHS09LR0dHR0s7Oz8zNzsfIyQaJuQB0pozL4YzI3re4uAGFtYDG3hOUwb+/wQB5rOvr
6wB2qdju9TWfxgBpniOcxeLj48vn8dvc3VKuzwB2qp6fos/Q0aXV6D+jxwB7rsXHyLu8vb27vCSc
xSGZwxyZxH3A2RuUv0+uzz+ozCedxgCDtABnnABroKutr/7+/n2/2LTd6wBvo9bX2OLo6lGv0C6d
xS6avjmmzLTR2uzr6m651RuXw4jF3CqfxySaxSadyAuRv9bd4cPExRiMuDKjyUWevNPS0sXl8BeY
xKytr8G/wABypXvC23vD3O73+3vE3cvU2PH5+7S1t7q7vCGVwO/v8JfM3zymyyyZwrWys+Hy90Ki
xK6qqg+TwBKXxMvMzaWtsK7U4jemzLXEygBxpW++2aCho97Z18bP0/T09fX29vb19ViuzdDR0crf
51qz01y00ujo6Onq6hCDs2Gpw3i71CqWv3S71nO92M/h52m207bJ0AN6rPPz9Nrh5Nvo7K/b6oTI
37Td7ABqneHi4yScxo/M4RiWwRqVwcro8n3B2lGoylStzszMzAAAACH5BAEAAP8ALAAAAAAuACAA
Bwj/AP8JHEjw3wEkEY74WOjrQhUNBSNKnCjRSoYKCOwJcKWpEAACBFBRGEKxZMkDjRAg2OBlQyYL
WhDEcOWxDwofv0zqHIhhDYIFC2p4MYFMS62ZaiYVWlJJAYIqO00KMlEjABYOQokaRbp0CYBKffpE
iDpxSKYC1gqswToUmYVaCFyp6QrgwwcCscaSJZhgQYBeAdRyqFBhgwWkGyct8WoXRZ8Ph/YOxMOB
CIUAHsBxwGQBAII1YwpMI5Brcd0PKFA4Q2ZFMgYteZqkwxyu1KQNJzQc+CdFCrxypyqdRoEPX6x7
ki/n2TfbAxtNRHYTVCWpWTRbuRoX7yMgZ9QSFQa0/7LU/BXygjIWXVOBTR2sxp7BxGpENgKbY+PR
reqyIOKnOh0M445AjTjDCgrPSBNFKt9w8wMVU5g0Bg8kDAAKOutQAkNEQNBwDRAEeVEcAV6w84Ay
KowQSRhmzNGAASIAYow2IP6DySPk8ANKCv1wINE2cpjxCUEgOIOPAKicQMMbKnhyhhg97HDNF4vs
IEYkNkzwjwSP/PHIE2VIgIdEnxjAiBwNGIKGDKS8I0sw2VAzApNOQimGLlyMAIkDw2yhZTF/KKGE
lxCEMtEPBtDhACQurLDCLkFIsoUeZLyRpx8OmEGHN3AEcU0HkFAhUDFulDroJvOU5M44iDjgDTQO
1P/hzRw2IFJPGw3AAY0LI/SAwxc7jEKQI2mkEUipRoxp0g821AMIGlG0McockMzihx5c1LkDDmSg
UVAiafACRbGPVKDTFG3MYUYdLoThRxDE6DEMGUww8eQONGwTER9piFINFOPasaFJVIjTwC1xzOGP
A3HUKoIMDTwJR4QRgdBOJzq8UM0Lj5QihU5ZdGMOCSSYUwYzAwwkDhNtUKTBOZ10koMOoohihDwm
HZKPEDwb4fMe9An0g5Yl+SDKFTHnkMMLLQAjXUTxUCLEIyH0bIQAwuxVQhEMcEIIIUmHUEsWGCQg
xQEaIFGAHV0+QnUIIWwyg2T/3MPLDQwwcAUhTjiswYsQl1SAxQKmbBJCIMe6ISjVmXwsWQKJEJJE
3l1/TY8O4wZyh8ZQ3IF4qX9cggTdAmEwCAMs3IB311fsDfbMGv97BxSBQBAP6QMN0QUhLCSRhOp5
e923zDpk/EIaRdyO+0C/eHBHEiz0vjrrfMfciSKD4LJ8RBEk88IN0ff+O/CEVEPLGK1tH1ECM7Dx
RDWdcMLJFTpUQ44jfCyjvlShZNDE/0QAgT6ypr6AAAA7
            """),

        'LegacySwitch': PhotoImage( data=r"""
R0lGODlhMgAYAPcAAAEBAXmDjbe4uAE5cjF7xwFWq2Sa0S9biSlrrdTW1k2Ly02a5xUvSQFHjmep
6bfI2Q5SlQIYLwFfvj6M3Jaan8fHyDuFzwFp0Vah60uU3AEiRhFgrgFRogFr10N9uTFrpytHYQFM
mGWt9wIwX+bm5kaT4gtFgR1cnJPF9yt80CF0yAIMGHmp2c/P0AEoUb/P4Fei7qK4zgpLjgFkyQlf
t1mf5jKD1WWJrQ86ZwFAgBhYmVOa4MPV52uv8y+A0iR3ywFbtUyX5ECI0Q1UmwIcOUGQ3RBXoQI0
aRJbpr3BxVeJvQUJDafH5wIlS2aq7xBmv52lr7fH12el5Wml3097ph1ru7vM3HCz91Ke6lid40KQ
4GSQvgQGClFnfwVJjszMzVCX3hljrdPT1AFLlBRnutPf6yd5zjeI2QE9eRBdrBNVl+3v70mV4ydf
lwMVKwErVlul8AFChTGB1QE3bsTFxQImTVmAp0FjiUSM1k+b6QQvWQ1SlxMgLgFixEqU3xJhsgFT
pn2Xs5OluZ+1yz1Xb6HN+Td9wy1zuYClykV5r0x2oeDh4qmvt8LDwxhuxRlLfyRioo2124mft9bi
71mDr7fT79nl8Z2hpQs9b7vN4QMQIOPj5XOPrU2Jx32z6xtvwzeBywFFikFnjwcPFa29yxJjuFmP
xQFv3qGxwRc/Z8vb6wsRGBNqwqmpqTdvqQIbNQFPngMzZAEfP0mQ13mHlQFYsAFnznOXu2mPtQxj
vQ1Vn4Ot1+/x8my0/CJgnxNNh8DT5CdJaWyx+AELFWmt8QxPkxBZpwMFB015pgFduGCNuyx7zdnZ
2WKm6h1xyOPp8aW70QtPkUmM0LrCyr/FyztljwFPm0OJzwFny7/L1xFjswE/e12i50iR2VR8o2Gf
3xszS2eTvz2BxSlloQdJiwMHDzF3u7bJ3T2I1WCp8+Xt80FokQFJklef6mORw2ap7SJ1y77Q47nN
3wFfu1Kb5cXJyxdhrdDR0wlNkTSF11Oa4yp4yQEuW0WQ3QIDBQI7dSH5BAEAAAAALAAAAAAyABgA
Bwj/AAEIHDjKF6SDvhImPMHwhA6HOiLqUENRDYSLEIplxBcNHz4Z5GTI8BLKS5OBA1Ply2fDhxwf
PlLITGFmmRkzP+DlVKHCmU9nnz45csSqKKsn9gileZKrVC4aRFACOGZu5UobNuRohRkzhc2b+36o
qCaqrFmzZEV1ERBg3BOmMl5JZTBhwhm7ZyycYZnvJdeuNl21qkCHTiPDhxspTtKoQgUKCJ6wehMV
5QctWupeo6TkjOd8e1lmdQkTGbTTMaDFiDGINeskX6YhEicUiQa5A/kUKaFFwQ0oXzjZ8Tbcm3Hj
irwpMtTSgg9QMJf5WEZ9375AiED19ImpSQSUB4Kw/8HFSMyiRWJaqG/xhf2X91+oCbmq1e/MFD/2
EcApVkWVJhp8J9AqsywQxDfAbLJJPAy+kMkL8shjxTkUnhOJZ5+JVp8cKfhwxwdf4fQLgG4MFAwW
KOZRAxM81EAPPQvoE0QQfrDhx4399OMBMjz2yCMVivCoCAWXKLKMTPvoUYcsKwi0RCcwYCAlFjU0
A6OBM4pXAhsl8FYELYWFWZhiZCbRQgIC2AGTLy408coxAoEDx5wwtGPALTVg0E4NKC7gp4FsBKoA
Ki8U+oIVmVih6DnZPMBMAlGwIARWOLiggSYC+ZNIOulwY4AkSZCyxaikbqHMqaeaIp4+rAaxQxBg
2P+IozuRzvLZIS4syYVAfMAhwhSC1EPCGoskIIYY9yS7Hny75OFnEIAGyiVvWkjjRxF11fXIG3WU
KNA6wghDTCW88PKMJZOkm24Z7LarSjPtoIjFn1lKyyVmmBVhwRtvaDDMgFL0Eu4VhaiDwhXCXNFD
D8QQw7ATEDsBw8RSxotFHs7CKJ60XWrRBj91EOGPQCA48c7J7zTjSTPctOzynjVkkYU+O9S8Axg4
Z6BzBt30003Ps+AhNB5C4PCGC5gKJMMTZJBRytOl/CH1HxvQkMbVVxujtdZGGKGL17rsEfYQe+xR
zNnFcGQCv7LsKlAtp8R9Sgd0032BLXjPoPcMffTd3YcEgAMOxOBA1GJ4AYgXAMjiHDTgggveCgRI
3RfcnffefgcOeDKEG3444osDwgEspMNiTQhx5FoOShxcrrfff0uQjOycD+554qFzMHrpp4cwBju/
5+CmVNbArnntndeCO+O689777+w0IH0o1P/TRJMohRA4EJwn47nyiocOSOmkn/57COxE3wD11Mfh
fg45zCGyVF4Ufvvyze8ewv5jQK9++6FwXxzglwM0GPAfR8AeSo4gwAHCbxsQNCAa/kHBAVhwAHPI
4BE2eIRYeHAEIBwBP0Y4Qn41YWRSCQgAOw==
            """),

        'LegacyRouter': PhotoImage( data=r"""
R0lGODlhMgAYAPcAAAEBAXZ8gQNAgL29vQNctjl/xVSa4j1dfCF+3QFq1DmL3wJMmAMzZZW11dnZ
2SFrtyNdmTSO6gIZMUKa8gJVqEOHzR9Pf5W74wFjxgFx4jltn+np6Eyi+DuT6qKiohdtwwUPGWiq
6ymF4LHH3Rh11CV81kKT5AMoUA9dq1ap/mV0gxdXlytRdR1ptRNPjTt9vwNgvwJZsX+69gsXJQFH
jTtjizF0tvHx8VOm9z2V736Dhz2N3QM2acPZ70qe8gFo0HS19wVRnTiR6hMpP0eP1i6J5iNlqAtg
tktjfQFu3TNxryx4xAMTIzOE1XqAh1uf5SWC4AcfNy1XgQJny93n8a2trRh312Gt+VGm/AQIDTmB
yAF37QJasydzvxM/ayF3zhdLf8zLywFdu4i56gFlyi2J4yV/1w8wUo2/8j+X8D2Q5Eee9jeR7Uia
7DpeggFt2QNPm97e3jRong9bpziH2DuT7aipqQoVICmG45vI9R5720eT4Q1hs1er/yVVhwJJktPh
70tfdbHP7Xev5xs5V7W1sz9jhz11rUVZcQ9WoCVVhQk7cRdtwWuw9QYOFyFHbSBnr0dznxtWkS18
zKfP9wwcLAMHCwFFiS5UeqGtuRNNiwMfPS1hlQMtWRE5XzGM5yhxusLCwCljnwMdOFWh7cve8pG/
7Tlxp+Tr8g9bpXF3f0lheStrrYu13QEXLS1ppTV3uUuR1RMjNTF3vU2X4TZupwRSolNne4nB+T+L
2YGz4zJ/zYe99YGHjRdDcT95sx09XQldsgMLEwMrVc/X3yN3yQ1JhTRbggsdMQNfu9HPz6WlpW2t
7RctQ0GFyeHh4dvl8SBZklCb5kOO2kWR3Vmt/zdjkQIQHi90uvPz8wIVKBp42SV5zbfT7wtXpStV
fwFWrBVvyTt3swFz5kGBv2+1/QlbrVFjdQM7d1+j54i67UmX51qn9i1vsy+D2TuR5zddhQsjOR1t
u0GV6ghbsDVZf4+76RRisent8Xd9hQFBgwFNmwJLlcPDwwFr1z2T5yH5BAEAAAAALAAAAAAyABgA
Bwj/AAEIHEiQYJY7Qwg9UsTplRIbENuxEiXJgpcz8e5YKsixY8Essh7JcbbOBwcOa1JOmJAmTY4c
HeoIabJrCShI0XyB8YRso0eOjoAdWpciBZajJ1GuWcnSZY46Ed5N8hPATqEBoRB9gVJsxRlhPwHI
0kDkVywcRpGe9LF0adOnMpt8CxDnxg1o9lphKoEACoIvmlxxvHOKVg0n/Tzku2WoVoU2J1P6WNkS
rtwADuxCG/MOjwgRUEIjGG3FhaOBzaThiDSCil27G8Isc3LLjZwXsA6YYJmDjhTMmseoKQIFDx7R
oxHo2abnwygAlUj1mV6tWjlelEpRwfd6gzI7VeJQ/2vZoVaDUqigqftXpH0R46H9Kl++zUo4JnKq
9dGvv09RHFhcIUMe0NiFDyql0OJUHWywMc87TXRhhCRGiHAccvNZUR8JxpDTH38p9HEUFhxgMSAv
jbBjQge8PSXEC6uo0IsHA6gAAShmgCbffNtsQwIJifhRHX/TpUUiSijlUk8AqgQixSwdNBjCa7CF
oVggmEgCyRf01WcFCYvYUgB104k4YlK5HONEXXfpokYdMrXRAzMhmNINNNzB9p0T57AgyZckpKKP
GFNgw06ZWKR10jTw6MAmFWj4AJcQQkQQwSefvFeGCemMIQggeaJywSQ/wgHOAmJskQEfWqBlFBEH
1P/QaGY3QOpDZXA2+A6m7hl3IRQKGDCIAj6iwE8yGKC6xbJv8IHNHgACQQybN2QiTi5NwdlBpZdi
isd7vyanByOJ7CMGGRhgwE+qyy47DhnBPLDLEzLIAEQjBtChRmVPNWgpr+Be+Nc9icARww9TkIEu
DAsQ0O7DzGIQzD2QdDEJHTsIAROc3F7qWQncyHPPHN5QQAAG/vjzw8oKp8sPPxDH3O44/kwBQzLB
xBCMOTzzHEMMBMBARgJvZJBBEm/4k0ACKydMBgwYoKNNEjJXbTXE42Q9jtFIp8z0Dy1jQMA1AGzi
z9VoW7310V0znYDTGMQgwUDXLDBO2nhvoTXbbyRk/XXL+pxWkAT8UJ331WsbnbTSK8MggDZhCTOM
LQkcjvXeSPedAAw0nABWWARZIgEDfyTzxt15Z53BG1PEcEknrvgEelhZMDHKCTwI8EcQFHBBAAFc
gGPLHwLwcMIo12Qxu0ABAQA7
            """),

        'Controller': PhotoImage( data=r"""
            R0lGODlhMAAwAPcAAAEBAWfNAYWFhcfHx+3t6/f390lJUaWlpfPz8/Hx72lpaZGRke/v77m5uc0B
            AeHh4e/v7WNjY3t7e5eXlyMjI4mJidPT0+3t7f///09PT7Ozs/X19fHx8ZWTk8HBwX9/fwAAAAAA
            AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
            AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
            AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
            AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
            AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
            AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
            AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
            AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
            AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
            AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
            AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA
            AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAACH5BAEAAAAALAAAAAAwADAA
            Bwj/AAEIHEiwoMGDCBMqXMiwocOHECNKnEixosWLGAEIeMCxo8ePHwVkBGABg8mTKFOmtDByAIYN
            MGPCRCCzQIENNzEMGOkBAwIKQIMKpYCgKAIHCDB4GNkAA4OnUJ9++CDhQ1QGFzA0GKkBA4GvYMOK
            BYtBA1cNaNOqXcuWq8q3b81m7Cqzbk2bMMu6/Tl0qFEEAZLKxdj1KlSqVA3rnet1rOOwiwmznUzZ
            LdzLJgdfpIv3pmebN2Pm1GyRbocNp1PLNMDaAM3Im1/alQk4gO28pCt2RdCBt+/eRg8IP1AUdmmf
            f5MrL56bYlcOvaP7Xo6Ag3HdGDho3869u/YE1507t+3AgLz58ujPMwg/sTBUCAzgy49PH0LW5u0x
            XFiwvz////5dcJ9bjxVIAHsSdUXAAgs2yOCDDn6FYEQaFGDgYxNCpEFfHHKIX4IDhCjiiCSS+CGF
            FlCmogYpcnVABTDGKGOMAlRQYwUHnKjhAjX2aOOPN8LImgAL6PiQBhLMqCSNAThQgQRGOqRBBD1W
            aaOVAggnQARRNqRBBxmEKeaYZIrZQZcMKbDiigqM5OabcMYp55x01ilnQAA7
            """),

        'Host': PhotoImage( data=r"""
            R0lGODlhIAAYAPcAMf//////zP//mf//Zv//M///AP/M///MzP/M
            mf/MZv/MM//MAP+Z//+ZzP+Zmf+ZZv+ZM/+ZAP9m//9mzP9mmf9m
            Zv9mM/9mAP8z//8zzP8zmf8zZv8zM/8zAP8A//8AzP8Amf8AZv8A
            M/8AAMz//8z/zMz/mcz/Zsz/M8z/AMzM/8zMzMzMmczMZszMM8zM
            AMyZ/8yZzMyZmcyZZsyZM8yZAMxm/8xmzMxmmcxmZsxmM8xmAMwz
            /8wzzMwzmcwzZswzM8wzAMwA/8wAzMwAmcwAZswAM8wAAJn//5n/
            zJn/mZn/Zpn/M5n/AJnM/5nMzJnMmZnMZpnMM5nMAJmZ/5mZzJmZ
            mZmZZpmZM5mZAJlm/5lmzJlmmZlmZplmM5lmAJkz/5kzzJkzmZkz
            ZpkzM5kzAJkA/5kAzJkAmZkAZpkAM5kAAGb//2b/zGb/mWb/Zmb/
            M2b/AGbM/2bMzGbMmWbMZmbMM2bMAGaZ/2aZzGaZmWaZZmaZM2aZ
            AGZm/2ZmzGZmmWZmZmZmM2ZmAGYz/2YzzGYzmWYzZmYzM2YzAGYA
            /2YAzGYAmWYAZmYAM2YAADP//zP/zDP/mTP/ZjP/MzP/ADPM/zPM
            zDPMmTPMZjPMMzPMADOZ/zOZzDOZmTOZZjOZMzOZADNm/zNmzDNm
            mTNmZjNmMzNmADMz/zMzzDMzmTMzZjMzMzMzADMA/zMAzDMAmTMA
            ZjMAMzMAAAD//wD/zAD/mQD/ZgD/MwD/AADM/wDMzADMmQDMZgDM
            MwDMAACZ/wCZzACZmQCZZgCZMwCZAABm/wBmzABmmQBmZgBmMwBm
            AAAz/wAzzAAzmQAzZgAzMwAzAAAA/wAAzAAAmQAAZgAAM+4AAN0A
            ALsAAKoAAIgAAHcAAFUAAEQAACIAABEAAADuAADdAAC7AACqAACI
            AAB3AABVAABEAAAiAAARAAAA7gAA3QAAuwAAqgAAiAAAdwAAVQAA
            RAAAIgAAEe7u7t3d3bu7u6qqqoiIiHd3d1VVVURERCIiIhEREQAA
            ACH5BAEAAAAALAAAAAAgABgAAAiNAAH8G0iwoMGDCAcKTMiw4UBw
            BPXVm0ixosWLFvVBHFjPoUeC9Tb+6/jRY0iQ/8iVbHiS40CVKxG2
            HEkQZsyCM0mmvGkw50uePUV2tEnOZkyfQA8iTYpTKNOgKJ+C3AhO
            p9SWVaVOfWj1KdauTL9q5UgVbFKsEjGqXVtP40NwcBnCjXtw7tx/
            C8cSBBAQADs=
        """ ),

        'OldSwitch': PhotoImage( data=r"""
            R0lGODlhIAAYAPcAMf//////zP//mf//Zv//M///AP/M///MzP/M
            mf/MZv/MM//MAP+Z//+ZzP+Zmf+ZZv+ZM/+ZAP9m//9mzP9mmf9m
            Zv9mM/9mAP8z//8zzP8zmf8zZv8zM/8zAP8A//8AzP8Amf8AZv8A
            M/8AAMz//8z/zMz/mcz/Zsz/M8z/AMzM/8zMzMzMmczMZszMM8zM
            AMyZ/8yZzMyZmcyZZsyZM8yZAMxm/8xmzMxmmcxmZsxmM8xmAMwz
            /8wzzMwzmcwzZswzM8wzAMwA/8wAzMwAmcwAZswAM8wAAJn//5n/
            zJn/mZn/Zpn/M5n/AJnM/5nMzJnMmZnMZpnMM5nMAJmZ/5mZzJmZ
            mZmZZpmZM5mZAJlm/5lmzJlmmZlmZplmM5lmAJkz/5kzzJkzmZkz
            ZpkzM5kzAJkA/5kAzJkAmZkAZpkAM5kAAGb//2b/zGb/mWb/Zmb/
            M2b/AGbM/2bMzGbMmWbMZmbMM2bMAGaZ/2aZzGaZmWaZZmaZM2aZ
            AGZm/2ZmzGZmmWZmZmZmM2ZmAGYz/2YzzGYzmWYzZmYzM2YzAGYA
            /2YAzGYAmWYAZmYAM2YAADP//zP/zDP/mTP/ZjP/MzP/ADPM/zPM
            zDPMmTPMZjPMMzPMADOZ/zOZzDOZmTOZZjOZMzOZADNm/zNmzDNm
            mTNmZjNmMzNmADMz/zMzzDMzmTMzZjMzMzMzADMA/zMAzDMAmTMA
            ZjMAMzMAAAD//wD/zAD/mQD/ZgD/MwD/AADM/wDMzADMmQDMZgDM
            MwDMAACZ/wCZzACZmQCZZgCZMwCZAABm/wBmzABmmQBmZgBmMwBm
            AAAz/wAzzAAzmQAzZgAzMwAzAAAA/wAAzAAAmQAAZgAAM+4AAN0A
            ALsAAKoAAIgAAHcAAFUAAEQAACIAABEAAADuAADdAAC7AACqAACI
            AAB3AABVAABEAAAiAAARAAAA7gAA3QAAuwAAqgAAiAAAdwAAVQAA
            RAAAIgAAEe7u7t3d3bu7u6qqqoiIiHd3d1VVVURERCIiIhEREQAA
            ACH5BAEAAAAALAAAAAAgABgAAAhwAAEIHEiwoMGDCBMqXMiwocOH
            ECNKnEixosWB3zJq3Mixo0eNAL7xG0mypMmTKPl9Cznyn8uWL/m5
            /AeTpsyYI1eKlBnO5r+eLYHy9Ck0J8ubPmPOrMmUpM6UUKMa/Ui1
            6saLWLNq3cq1q9evYB0GBAA7
        """ ),

        'NetLink': PhotoImage( data=r"""
            R0lGODlhFgAWAPcAMf//////zP//mf//Zv//M///AP/M///MzP/M
            mf/MZv/MM//MAP+Z//+ZzP+Zmf+ZZv+ZM/+ZAP9m//9mzP9mmf9m
            Zv9mM/9mAP8z//8zzP8zmf8zZv8zM/8zAP8A//8AzP8Amf8AZv8A
            M/8AAMz//8z/zMz/mcz/Zsz/M8z/AMzM/8zMzMzMmczMZszMM8zM
            AMyZ/8yZzMyZmcyZZsyZM8yZAMxm/8xmzMxmmcxmZsxmM8xmAMwz
            /8wzzMwzmcwzZswzM8wzAMwA/8wAzMwAmcwAZswAM8wAAJn//5n/
            zJn/mZn/Zpn/M5n/AJnM/5nMzJnMmZnMZpnMM5nMAJmZ/5mZzJmZ
            mZmZZpmZM5mZAJlm/5lmzJlmmZlmZplmM5lmAJkz/5kzzJkzmZkz
            ZpkzM5kzAJkA/5kAzJkAmZkAZpkAM5kAAGb//2b/zGb/mWb/Zmb/
            M2b/AGbM/2bMzGbMmWbMZmbMM2bMAGaZ/2aZzGaZmWaZZmaZM2aZ
            AGZm/2ZmzGZmmWZmZmZmM2ZmAGYz/2YzzGYzmWYzZmYzM2YzAGYA
            /2YAzGYAmWYAZmYAM2YAADP//zP/zDP/mTP/ZjP/MzP/ADPM/zPM
            zDPMmTPMZjPMMzPMADOZ/zOZzDOZmTOZZjOZMzOZADNm/zNmzDNm
            mTNmZjNmMzNmADMz/zMzzDMzmTMzZjMzMzMzADMA/zMAzDMAmTMA
            ZjMAMzMAAAD//wD/zAD/mQD/ZgD/MwD/AADM/wDMzADMmQDMZgDM
            MwDMAACZ/wCZzACZmQCZZgCZMwCZAABm/wBmzABmmQBmZgBmMwBm
            AAAz/wAzzAAzmQAzZgAzMwAzAAAA/wAAzAAAmQAAZgAAM+4AAN0A
            ALsAAKoAAIgAAHcAAFUAAEQAACIAABEAAADuAADdAAC7AACqAACI
            AAB3AABVAABEAAAiAAARAAAA7gAA3QAAuwAAqgAAiAAAdwAAVQAA
            RAAAIgAAEe7u7t3d3bu7u6qqqoiIiHd3d1VVVURERCIiIhEREQAA
            ACH5BAEAAAAALAAAAAAWABYAAAhIAAEIHEiwoEGBrhIeXEgwoUKG
            Cx0+hGhQoiuKBy1irChxY0GNHgeCDAlgZEiTHlFuVImRJUWXEGEy
            lBmxI8mSNknm1Dnx5sCAADs=
        """ )
    }

def addDictOption( opts, choicesDict, default, name, helpStr=None ):
    """Convenience function to add choices dicts to OptionParser.
       opts: OptionParser instance
       choicesDict: dictionary of valid choices, must include default
       default: default choice key
       name: long option name
       help: string"""
    if default not in choicesDict:
        raise Exception( 'Invalid  default %s for choices dict: %s' %
                         ( default, name ) )
    if not helpStr:
        helpStr = ( '|'.join( sorted( choicesDict.keys() ) ) +
                    '[,param=value...]' )
    opts.add_option( '--' + name,
                     type='string',
                     default = default,
                     help = helpStr )

if __name__ == '__main__':
    setLogLevel( 'info' )
    app = MiniEdit()
    app.parseArgs()
    ### import topology if specified ###
    app.importTopo()
    app.after( 150, app.openFromArgs )
    app.mainloop()
