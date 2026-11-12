module Exercise {
    exception StudentNotRegisteredException {
        string reason;
    }

    sequence<int> NumberSeq;

    interface MaxMinService {
        //Register receives id and name and returns a numeric sequence.
        NumberSeq registerStudent(string id, string nombre);

        //Receives the max and min values of the returned sequence.
        void sendMaxMin(string id, int maximo, int minimo) throws StudentNotRegisteredException;
    };
};