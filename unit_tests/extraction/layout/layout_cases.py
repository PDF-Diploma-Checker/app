# -*- coding: utf-8 -*-
"""Invented layouts with invented text. CASES: name -> (body, expected units, options). A unit: (kind, start, end);
kind "P" paragraph, "L" list item, "C" caption, "H" heading. Every expected unit must come out as one unit."""

F = ("Uprawa pomidorów w szklarni wymaga stałego nadzorowania temperatury powietrza oraz wilgotności podłoża "
     "w każdej części obiektu, co pozwala dobrać częstotliwość podlewania i wietrzenia do potrzeb roślin "
     "w kolejnych tygodniach sezonu.")
FS, FE = "Uprawa pomidorów w szklarni", "tygodniach sezonu."
A = ("Odczyty czujników porównano z notatkami ogrodnika prowadzonymi przez cały sezon i uznano je za zgodne, "
     "co cieszy zespół.")
A_FULL = ("Odczyty czujników porównano z notatkami ogrodnika prowadzonymi przez cały sezon i uznano je za bardzo "
          "dobrze zgodne ze sobą, co potwierdza przydatność systemu.")
AS, AE = "Odczyty czujników porównano", "cieszy zespół."
B = ("Następnie oceniono wpływ częstotliwości nawadniania na tempo wzrostu sadzonek oraz zużycie wody potrzebnej do "
     "ich prawidłowego rozwoju w okresie letnim.")
BS, BE = "Następnie oceniono wpływ", "okresie letnim."
P = lambda s, e: ("P", s, e)
L = lambda s, e: ("L", s, e)
C = lambda s, e: ("C", s, e)
H = lambda s, e: ("H", s, e)
PF, PA, PB = P(FS, FE), P(AS, AE), P(BS, BE)
BLOCK = r"\setlength{\parindent}{0pt}\setlength{\parskip}{8pt}" + "\n"
TIGHT = r"\setlength{\parindent}{0pt}" + "\n"
FIG = r"\begin{center}\includegraphics[width=6cm,height=3.5cm]{fig.png}\end{center}" + "\n"


def narrow(first):
    """The text width becomes that of the first sentence: what follows it cannot fit on its line."""
    return (r"\newlength{\W}\settowidth{\W}{%s}\addtolength{\W}{1pt}" % first
            + r"\setlength{\textwidth}{\W}\setlength{\hsize}{\W}\setlength{\linewidth}{\W}\setlength{\columnwidth}{\W}"
            + "\n" + r"\setlength{\parindent}{0pt}\raggedright" + "\n")


def full_sentence(name, following):
    one = "Doświadczenie przeprowadzono dla czterech odmian rosnących w jednej szklarni."
    text = one + " " + following
    return name, (narrow(one) + text, [P("Doświadczenie przeprowadzono dla", following[-18:])], {})


CASES = {
    "wciecia_dwa_akapity": (A + "\n\n" + B, [PA, PB], {}),
    "bez_wciec_z_odstepem": (BLOCK + A + "\n\n" + B, [PA, PB], {}),
    "bez_wciec_bez_odstepu": (TIGHT + A + "\n\n" + B + "\n\n" + F, [PA, PB, PF], {}),
    "justowany_zdania_w_srodku": (F + " " + A + " " + B, [P(FS, BE)], {}),
    "koniec_cudzyslow": (TIGHT + A[:-1] + " znany jako ``zbiór udany.''\n\n" + B,
                         [P(AS, "udany.”"), PB], {}),
    "koniec_nawias": (TIGHT + A[:-1] + " (por. dodatek drugi.)\n\n" + B, [P(AS, "drugi.)"), PB], {}),
    "koniec_odwolanie": (TIGHT + A[:-1] + " [7].\n\n" + B, [P(AS, "[7]."), PB], {}),
    "koniec_rok": (TIGHT + A[:-1] + " w 2022 r.\n\n" + B, [P(AS, "2022 r."), PB], {}),
    "koniec_strona": (TIGHT + A[:-1] + " (Nowak, 2018, s. 12-14).\n\n" + B, [P(AS, "12-14)."), PB], {}),
    "koniec_pytajnik": (TIGHT + A[:-1] + " i czy to wystarcza?\n\n" + B, [P(AS, "wystarcza?"), PB], {}),
    "krotki_bez_kropki_z_odstepem": (BLOCK + A[:-1] + "\n\n" + B, [P(AS, "cieszy zespół"), PB], {}),
    "przed_lista_dwukropek": (A + " Wyróżnia się:\n" + r"\begin{itemize}\item odmiany wczesne,\item odmiany późne.\end{itemize}" + "\n" + B,
                              [P(AS, "Wyróżnia się:"), L("odmiany wczesne,", "odmiany wczesne,"), L("odmiany późne.", "odmiany późne."), PB], {}),
}
CASES.update(dict([
    full_sentence("lewy_dlugie_slowo", "Charakterystyczne przebarwienia liści zauważono u każdej z nich osobno i opisano."),
    full_sentence("lewy_skrot_wielkie", "LED zastosowano do doświetlania roślin w każdym rzędzie badanej części obiektu."),
    full_sentence("lewy_krotkie_slowo_W", "W dalszej części pracy omówiono uzyskane plony oraz ich przechowywanie."),
    full_sentence("lewy_srednie_slowo", "Plony zebrano w tabeli zbiorczej i porównano je z wynikami z poprzednich lat."),
]))
CASES.update({
    "wysrodkowany_tekst": (F + "\n\n" + r"\begin{center}Ogród otwarty od wiosny.\\Wstęp dla wszystkich chętnych.\\Zapraszamy w każdą sobotę.\end{center}",
                           [PF], {"note": "centred lines: must not break the paragraph above"}),
    "wzor_wyswietlany": (A + " Zależność opisuje wzór:\n" + r"\begin{equation}V_{n} = V_0 \frac{h_1 + k h_2 \cos \alpha}{h_2 + k h_1 \cos \alpha}\end{equation}" + "\n"
                         + r"\noindent gdzie $V_0$ oznacza objętość początkową wody w zbiorniku szklarni." + "\n\n" + B,
                         [P(AS, "opisuje wzór:"), P("gdzie", "zbiorniku szklarni."), PB],
                         {"formulas": ["Vn=V0", "kh1cosα"]}),
    "zdanie_przed_wzorem_i_nowy": (A + "\n" + r"\[ q = \frac{m}{t} \]" + "\n\n" + B, [PA, PB], {"formulas": ["q=m"]}),
    "wzor_wielowierszowy": (A + " Układ równań ma postać:\n" + r"\begin{eqnarray}y_1 &=& c_{11} x_1 + c_{12} x_2 \\ y_2 &=& c_{21} x_1 + c_{22} x_2 \end{eqnarray}" + "\n\n" + B,
                            [P(AS, "ma postać:"), PB], {"formulas": ["y1=c11x1", "y2=c21x1"]}),
    "wzor_w_zdaniu": (F[:-1] + r", przy czym $q = m/t$ oraz $\rho = m/V$ w każdym pomiarze. " + A + "\n\n" + B,
                      [P(FS, AE), PB], {}),
    "przypis": (A + r"\footnote{Pomiary wykonano w maju.} " + B + "\n\n" + F, [PF, P(AS, BE)], {}),
    "strona_pelny_wiersz_dalszy_ciag": (F + " " + A + r"\linebreak\vadjust{\newpage} " + B, [P(FS, BE)], {}),
    "strona_krotki_wiersz_nowy_akapit": (TIGHT + F + " " + A + "\n\n" + r"\newpage " + B, [P(FS, AE), PB], {}),
    "strona_dwustronny_dalszy_ciag": (F + " " + A + r"\linebreak\vadjust{\newpage} " + B + r"\linebreak\vadjust{\newpage} " + F,
                                      [P(FS, FE)], {"twoside": True}),
    "strona_dwustronny_krotki": (TIGHT + A + "\n\n" + r"\newpage " + B + "\n\n" + r"\newpage " + F, [PA, PB, PF], {"twoside": True}),
    "lista_punktowana_wielowierszowa": (F + "\n" + r"\begin{itemize}\item " + A + r"\item " + B + r"\end{itemize}" + "\n" + r"\noindent " + F,
                                        [PF, L(AS, AE), L(BS, BE)], {}),
    "lista_numerowana": (F + "\n" + r"\begin{enumerate}\item przygotowanie grządek;\item dobór nasion;\item ocena plonów.\end{enumerate}" + "\n" + r"\noindent " + B,
                         [PF, L("przygotowanie grządek;", "przygotowanie grządek;"), L("dobór nasion;", "dobór nasion;"), L("ocena plonów.", "ocena plonów."), PB], {}),
    "lista_myslniki": (F + "\n\n" + r"\noindent -- pierwsza odmiana ogórka,\\-- druga odmiana ogórka,\\-- trzecia odmiana ogórka." + "\n\n" + B,
                       [L("pierwsza odmiana", "ogórka,"), L("druga odmiana", "ogórka,"), L("trzecia odmiana", "ogórka."), PB], {}),
    "lista_litery": (F + "\n\n" + r"\noindent a) gleba piaszczysta,\\b) gleba gliniasta,\\c) torf ogrodniczy." + "\n\n" + B,
                     [L("gleba piaszczysta,", "piaszczysta,"), L("gleba gliniasta,", "gliniasta,"), L("torf", "ogrodniczy."), PB], {}),
    "falszywa_lista_liczba": (F[:-1] + r", co opisano w rozdziale\linebreak 3. Omówiono tam również sposób ustawiania czujników wilgotności. " + A,
                              [P(FS, AE)], {}),
    "falszywa_lista_rok": (F[:-1] + r", opracowane w roku\linebreak 2017. Od tego czasu metoda była wielokrotnie rozwijana. " + A,
                           [P(FS, AE)], {}),
    "podpis_jeden_wiersz": (F + "\n" + FIG + r"\begin{center}Rys. 1. Plan rozmieszczenia grządek\end{center}" + "\n" + B,
                            [PF, C("Rys. 1.", "grządek"), PB], {}),
    "podpis_dwa_wiersze": (F + "\n" + FIG + r"\begin{center}Rys. 3.4. Porównanie wysokości sadzonek trzech odmian\\pomidora po sześciu tygodniach od posadzenia w szklarni.\end{center}" + "\n" + B,
                           [PF, C("Rys. 3.4.", "w szklarni."), PB], {}),
    "podpis_trzy_wiersze": (F + "\n" + FIG + r"\begin{center}Rysunek 3: Porównanie zużycia wody przez sadzonki podlewane\\trzema sposobami w okresie od początku maja do\\końca sierpnia dla odmiany kontrolnej.\end{center}" + "\n" + B,
                            [PF, C("Rysunek 3:", "kontrolnej."), PB], {}),
    "podpis_bez_kropki_i_tekst": (TIGHT + F + "\n" + FIG + r"\begin{center}Rys. 4. Widok badanej grządki\end{center}" + "\n" + B + " " + A,
                                  [C("Rys. 4.", "grządki"), P(BS, AE)], {}),
    "podpis_i_zrodlo": (F + "\n" + FIG + r"\begin{center}Rys. 5. Widok szklarni\\Źródło: opracowanie własne.\end{center}" + "\n" + B,
                        [PF, C("Rys. 5.", "własne."), PB], {}),
    "tabela_podpis_nad": (F + "\n" + r"\begin{center}Tabela 1. Dawki nawożenia\\[4pt]\begin{tabular}{|l|c|}\hline Składnik & Dawka\\\hline Azot & 2,5\\\hline\end{tabular}\end{center}" + "\n" + B,
                          [PF, C("Tabela 1.", "nawożenia"), PB], {}),
    "tabela_zrodlo_pod": (F + "\n" + r"\begin{center}\begin{tabular}{|l|c|}\hline Składnik & Dawka\\\hline Azot & 2,5\\\hline\end{tabular}\\Źródło: opracowanie własne.\end{center}" + "\n" + B,
                          [PF, P("Źródło:", "własne."), PB], {}),
    "naglowek_section": (A + "\n" + r"\section*{2.1. Dobór odmian do uprawy}" + "\n" + B,
                         [PA, H("2.1.", "uprawy"), PB], {}),
    "naglowek_pogrubiony_bez_odstepu": (TIGHT + A + "\n\n" + r"\textbf{2.2. Sposoby nawadniania}\\" + "\n" + B,
                                        [PA, H("Sposoby", "nawadniania"), PB], {}),
    "lematy": (TIGHT + F + "\n\n" + r"\textbf{Uwaga 1.} \textit{Czujnik wymaga kalibracji.}" + "\n\n" + r"\textbf{Uwaga 2.} \textit{Odczyt bywa opóźniony.}" + "\n\n" + B,
               [PF, P("Uwaga 1.", "kalibracji."), P("Uwaga 2.", "opóźniony."), PB], {}),
    "kod": (A + " Fragment programu:\n" + r"\begin{verbatim}" + "\nfor day in range(7):\n    water(day)\n" + r"\end{verbatim}" + "\n" + B,
            [P(AS, "Fragment programu:"), PB], {}),
    # the last line of the paragraph is stretched to a full one: only the space under it ends the paragraph
    "pelny_ostatni_wiersz_z_odstepem": (BLOCK + F + "\n\n" + r"{\setlength{\parfillskip}{0pt}" + A_FULL + "}\n\n" + B,
                                        [PF, P(AS, "przydatność systemu."), PB], {}),
})
