# ClamAV (GPL-2.0, https://www.clamav.net) mit einem kleinen Web-Dienst davor.
# Vercel baut dieses Bild bei jeder neuen Fassung und betreibt es als internen Dienst.
FROM clamav/clamav:stable
# Python kommt aus dem amtlichen Bild (auch Alpine). Der Dienst braucht nur die Standardbibliothek.
COPY --from=python:3.14-alpine /usr/local/ /usr/local/
COPY dienst.py clamd.conf freshclam.conf /dienst/
# Die Signaturen im Bild sind schon ein paar Tage alt: beim Bauen die neuesten holen. Klappt das
# nicht, gelten die aus dem Bild -- der Dienst holt sie dann beim Start nach.
RUN freshclam --config-file=/dienst/freshclam.conf || echo "Es bleiben die Signaturen aus dem Bild."
USER clamav
EXPOSE 80
ENTRYPOINT []
CMD ["python3", "/dienst/dienst.py"]
