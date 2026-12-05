# Certificati pubblici Bambu Lab

`bambu-ca.pem` contiene esclusivamente certificati CA pubblici Bambu Lab, distribuiti per verificare l'identità TLS della stampante. Non contiene chiavi private.

Origine: https://github.com/Doridian/OpenBambuAPI/blob/main/examples/ca_cert.pem

Scaricato il 5 dicembre 2026 tramite HTTPS. I certificati identificano BBL Technologies Co., Ltd. e comprendono le CA storiche e le nuove CA2. Il client verifica sempre la catena e il numero di serie della stampante; il download non viene ripetuto a runtime. Per una CA personalizzata usare `P1S_CA_FILE`.
